"""Structural differences between two workflow definitions."""

from typing import Any

from flowcore.modules.workflows.diff import Change, EdgeChange, NodeField, compare


def node(node_id: str, **fields: Any) -> dict[str, Any]:
    return {"id": node_id, "type": "data.transform", "name": None, "config": {}} | fields


def edge(source: str, target: str, port: str = "main") -> dict[str, Any]:
    return {"from": source, "from_port": port, "to": target, "to_port": "main"}


def definition(*nodes: dict[str, Any], edges: list[Any] | None = None, **ui: Any) -> dict[str, Any]:
    return {"nodes": list(nodes), "edges": edges or [], "ui": ui}


def test_equal_definitions_have_no_difference() -> None:
    a = definition(node("a"), node("b"), edges=[edge("a", "b"), edge("a", "b", "other")])
    reordered = definition(node("b"), node("a"), edges=[edge("a", "b", "other"), edge("a", "b")])

    diff = compare(a, reordered)

    assert diff.nodes == []
    assert diff.edges == []
    assert not diff.layout_changed


def test_added_removed_and_changed_nodes() -> None:
    before = definition(node("a"), node("gone"), node("b", config={"set": {"x": 1}}))
    after = definition(
        node("a"), node("b", name="Shape", config={"set": {"x": 2}}, timeout_seconds=5), node("new")
    )

    diff = compare(before, after)

    assert [(n.node_id, n.change, n.changed) for n in diff.nodes] == [
        ("gone", Change.REMOVED, []),
        ("b", Change.CHANGED, [NodeField.NAME, NodeField.CONFIG, NodeField.TIMEOUT]),
        ("new", Change.ADDED, []),
    ]
    assert diff.nodes[0].after is None
    assert diff.nodes[2].before is None


def test_json_types_are_told_apart() -> None:
    before = definition(node("a", config={"values": [1, {"on": True}]}))
    after = definition(node("a", config={"values": [1, {"on": 1}]}))

    assert [n.changed for n in compare(before, after).nodes] == [[NodeField.CONFIG]]


def test_edges_are_compared_by_nodes_and_ports() -> None:
    before = definition(edges=[edge("a", "b"), edge("a", "c")])
    # Ports left out are the main port.
    after = definition(edges=[{"from": "a", "to": "b"}, edge("a", "c", "rejected")])

    assert compare(before, after).edges == [
        EdgeChange(Change.REMOVED, "a", "main", "c", "main"),
        EdgeChange(Change.ADDED, "a", "rejected", "c", "main"),
    ]


def test_moving_a_node_is_only_a_layout_change() -> None:
    diff = compare(definition(node("a"), x=1), definition(node("a"), x=2))

    assert diff.nodes == []
    assert diff.layout_changed
