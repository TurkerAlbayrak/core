"""What differs between two versions of a workflow: its nodes, their settings and edges."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from flowcore.modules.nodes.base import MAIN_PORT


class Change(StrEnum):
    ADDED = "added"
    REMOVED = "removed"
    CHANGED = "changed"


class NodeField(StrEnum):
    TYPE = "type"
    NAME = "name"
    CONFIG = "config"
    RETRY = "retry"
    TIMEOUT = "timeout_seconds"


@dataclass(frozen=True, slots=True)
class NodeChange:
    """``before`` / ``after`` are the node as stored; ``None`` on the side that lacks it."""

    node_id: str
    change: Change
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    changed: list[NodeField]


@dataclass(frozen=True, slots=True)
class EdgeChange:
    change: Change
    source: str
    source_port: str
    target: str
    target_port: str


@dataclass(frozen=True, slots=True)
class DefinitionDiff:
    nodes: list[NodeChange]
    edges: list[EdgeChange]
    layout_changed: bool  # only where nodes are drawn; it never changes what runs


def compare(before: dict[str, Any], after: dict[str, Any]) -> DefinitionDiff:
    """Nodes are matched by id, so a renamed id is one node removed and one added.

    The order of nodes and edges in the document means nothing and is ignored.
    """
    return DefinitionDiff(
        nodes=_nodes(before, after),
        edges=_edges(before, after),
        layout_changed=before.get("ui", {}) != after.get("ui", {}),
    )


def _nodes(before: dict[str, Any], after: dict[str, Any]) -> list[NodeChange]:
    old = {node["id"]: node for node in before["nodes"]}
    new = {node["id"]: node for node in after["nodes"]}
    changes = []
    for node_id in dict.fromkeys([*old, *new]):
        a, b = old.get(node_id), new.get(node_id)
        if a is None:
            changes.append(NodeChange(node_id, Change.ADDED, None, b, []))
        elif b is None:
            changes.append(NodeChange(node_id, Change.REMOVED, a, None, []))
        elif fields := [f for f in NodeField if not _same(a.get(f.value), b.get(f.value))]:
            changes.append(NodeChange(node_id, Change.CHANGED, a, b, fields))
    return changes


def _edges(before: dict[str, Any], after: dict[str, Any]) -> list[EdgeChange]:
    old, new = _edge_keys(before.get("edges", [])), _edge_keys(after.get("edges", []))
    return [
        *(EdgeChange(Change.REMOVED, *edge) for edge in old if edge not in new),
        *(EdgeChange(Change.ADDED, *edge) for edge in new if edge not in old),
    ]


def _edge_keys(edges: Iterable[dict[str, Any]]) -> dict[tuple[str, str, str, str], None]:
    # A dict keeps the order of the document.
    return dict.fromkeys(
        (e["from"], e.get("from_port", MAIN_PORT), e["to"], e.get("to_port", MAIN_PORT))
        for e in edges
    )


def _same(a: Any, b: Any) -> bool:
    """Equality of JSON values; unlike Python, ``1`` and ``true`` differ."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[key], b[key]) for key in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_same, a, b))
    return isinstance(a, bool) == isinstance(b, bool) and bool(a == b)
