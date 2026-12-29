from typing import Any

from flowcore.models import NodeRun
from flowcore.modules.executions.diff import Part, compare
from flowcore.modules.executions.state import NodeRunStatus


def run(node_id: str, output: Any = None, attempt: int = 1, **values: Any) -> NodeRun:
    values = {"status": NodeRunStatus.SUCCEEDED, "input": {"items": []}} | values
    return NodeRun(node_id=node_id, attempt=attempt, output=output, **values)


def test_only_the_parts_that_differ_are_named() -> None:
    left = [run("a", {"x": 1, "y": 2}), run("b", {"x": 1}), run("c", {"x": 1})]
    failed = run("c", status=NodeRunStatus.FAILED, error={"message": "no"})
    right = [run("a", {"y": 2, "x": 1}), run("b", {"x": 2}), failed]

    assert [(d.node_id, d.changed) for d in compare(left, right)] == [
        ("a", []),
        ("b", [Part.OUTPUT]),
        ("c", [Part.STATUS, Part.OUTPUT, Part.ERROR]),
    ]


def test_the_latest_attempts_are_compared() -> None:
    left = [run("a", status=NodeRunStatus.FAILED), run("a", {"x": 1}, attempt=2)]

    [diff] = compare(left, [run("a", {"x": 1})])

    assert diff.changed == []
    assert diff.left is left[1]


def test_a_node_on_one_side_only_comes_with_nothing_on_the_other() -> None:
    first, second = compare([run("old")], [run("new")])

    assert (first.node_id, first.right) == ("old", None)
    assert (second.node_id, second.left) == ("new", None)
    assert Part.STATUS in first.changed
    assert Part.STATUS in second.changed


def test_values_of_different_json_types_differ() -> None:
    [diff] = compare([run("a", {"x": 1})], [run("a", {"x": True})])

    assert diff.changed == [Part.OUTPUT]
