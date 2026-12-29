"""What differs between two executions of a workflow, node by node."""

import json
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from flowcore.modules.executions import planner
from flowcore.modules.executions.models import NodeRun


class Part(StrEnum):
    STATUS = "status"
    INPUT = "input"
    OUTPUT = "output"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class NodeDiff:
    """The latest attempt of a node on each side; ``None`` where it has no run."""

    node_id: str
    left: NodeRun | None
    right: NodeRun | None
    changed: list[Part]


def compare(left: Iterable[NodeRun], right: Iterable[NodeRun]) -> list[NodeDiff]:
    """Nodes in the order they were planned on the left, then those only on the right.

    Durations always differ a little, so they never count as a change.
    """
    a, b = planner.latest_attempts(left), planner.latest_attempts(right)
    return [
        NodeDiff(node_id, a.get(node_id), b.get(node_id), _changed(a.get(node_id), b.get(node_id)))
        for node_id in dict.fromkeys([*a, *b])
    ]


def _changed(left: NodeRun | None, right: NodeRun | None) -> list[Part]:
    return [
        part
        for part in Part
        if _canonical(getattr(left, part, None)) != _canonical(getattr(right, part, None))
    ]


def _canonical(value: Any) -> str:
    # As text, because Python considers 1, 1.0 and True equal.
    return json.dumps(value, sort_keys=True)
