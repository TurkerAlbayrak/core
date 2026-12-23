"""Compiles a workflow definition into the graph the engine runs.

The definition is validated first, so a compiled DAG always has exactly one trigger, no
cycles and only registered node types. Versions never change (ADR-0005), so compiled
DAGs are cached by the version checksum.
"""

import heapq
from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from flowcore.core.errors import ErrorDetail, UnprocessableError
from flowcore.modules.nodes.base import NodeCategory
from flowcore.modules.nodes.registry import NodeClass, NodeRegistry
from flowcore.modules.workflows.definition import EdgeSpec, NodeSpec
from flowcore.modules.workflows.validation import validate_definition


class CycleError(ValueError):
    def __init__(self, nodes: Iterable[str]) -> None:
        self.nodes = sorted(nodes)
        super().__init__("Workflow contains a cycle through: " + ", ".join(self.nodes))


class InvalidWorkflowError(UnprocessableError):
    code = "workflow.invalid_definition"
    message = "Workflow definition is invalid"


def topological_order(nodes: Sequence[str], edges: Iterable[tuple[str, str]]) -> list[str]:
    """Kahn's algorithm in O(V + E log V).

    Ties are broken by position in ``nodes``, so the order is stable across runs.
    Raises :class:`CycleError` naming the nodes that could not be ordered.
    """
    position = {node: i for i, node in enumerate(nodes)}
    successors: dict[str, list[str]] = {node: [] for node in nodes}
    in_degree = dict.fromkeys(nodes, 0)
    for source, target in edges:
        successors[source].append(target)
        in_degree[target] += 1

    ready = [position[node] for node in nodes if in_degree[node] == 0]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        node = nodes[heapq.heappop(ready)]
        order.append(node)
        for child in successors[node]:
            in_degree[child] -= 1
            if in_degree[child] == 0:
                heapq.heappush(ready, position[child])

    if len(order) < len(nodes):
        raise CycleError(set(nodes) - set(order))
    return order


@dataclass(frozen=True, slots=True)
class DagNode:
    spec: NodeSpec
    node_class: NodeClass

    @property
    def id(self) -> str:
        return self.spec.id


@dataclass(frozen=True, slots=True)
class CompiledDag:
    """An immutable, validated workflow graph."""

    nodes: Mapping[str, DagNode]
    incoming: Mapping[str, tuple[EdgeSpec, ...]]
    outgoing: Mapping[str, tuple[EdgeSpec, ...]]
    trigger: str
    order: tuple[str, ...]  # topological
    ancestors: Mapping[str, frozenset[str]]

    def parents(self, node_id: str) -> list[str]:
        return list(dict.fromkeys(edge.source for edge in self.incoming[node_id]))

    def children(self, node_id: str) -> list[str]:
        return list(dict.fromkeys(edge.target for edge in self.outgoing[node_id]))

    def roots(self) -> list[str]:
        """Nodes without incoming edges: the trigger (validation forbids any other)."""
        return [node_id for node_id in self.order if not self.incoming[node_id]]


def compile_dag(raw: Any, registry: NodeRegistry) -> CompiledDag:
    """Validate and compile a definition document; raises :class:`InvalidWorkflowError`."""
    result = validate_definition(raw, registry)
    definition = result.definition
    if definition is None or result.issues:
        raise InvalidWorkflowError(
            details=[
                ErrorDetail(message=issue.message, loc=["definition", *issue.path], type=issue.code)
                for issue in result.issues
            ]
        )

    nodes = {spec.id: DagNode(spec, registry.require(spec.type)) for spec in definition.nodes}
    incoming: dict[str, list[EdgeSpec]] = {node_id: [] for node_id in nodes}
    outgoing: dict[str, list[EdgeSpec]] = {node_id: [] for node_id in nodes}
    for edge in definition.edges:
        outgoing[edge.source].append(edge)
        incoming[edge.target].append(edge)

    order = topological_order(list(nodes), ((e.source, e.target) for e in definition.edges))
    ancestors: dict[str, frozenset[str]] = {}
    for node_id in order:  # parents come first, so their sets are complete
        found: set[str] = set()
        for edge in incoming[node_id]:
            found.add(edge.source)
            found |= ancestors[edge.source]
        ancestors[node_id] = frozenset(found)

    (trigger,) = (
        n for n, node in nodes.items() if node.node_class.category is NodeCategory.TRIGGER
    )
    return CompiledDag(
        nodes=MappingProxyType(nodes),
        incoming=MappingProxyType({k: tuple(v) for k, v in incoming.items()}),
        outgoing=MappingProxyType({k: tuple(v) for k, v in outgoing.items()}),
        trigger=trigger,
        order=tuple(order),
        ancestors=MappingProxyType(ancestors),
    )


class DagCache:
    """Least-recently-used cache of compiled DAGs keyed by version checksum."""

    def __init__(self, registry: NodeRegistry, *, max_size: int = 256) -> None:
        self.registry = registry
        self.max_size = max_size
        self._entries: OrderedDict[str, CompiledDag] = OrderedDict()

    def get(self, checksum: str, raw: Any) -> CompiledDag:
        dag = self._entries.get(checksum)
        if dag is not None:
            self._entries.move_to_end(checksum)
            return dag
        dag = compile_dag(raw, self.registry)
        self._entries[checksum] = dag
        if len(self._entries) > self.max_size:
            self._entries.popitem(last=False)
        return dag

    def __len__(self) -> int:
        return len(self._entries)
