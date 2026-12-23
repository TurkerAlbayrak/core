"""The data contract between nodes.

Nodes exchange lists of items (JSON objects). A node's result holds items per output
port plus metadata, and is stored in ``node_runs.output`` as::

    {"ports": {"main": [{"id": 1}]}, "metadata": {"status_code": 200}}

A node receives the items of every *active* incoming edge, in edge order. An edge is
active when its source succeeded and put at least one item on the edge's port, so the
unselected branch of an If node receives nothing. The trigger receives the execution
input as its only item. A node with several input ports (Merge) also gets its items per
port, stored as ``ports`` next to ``items``.

Before a node runs, the ``{{ }}`` expressions in its config are resolved against its
ancestors' results; the items and the resolved config are stored in ``node_runs.input``
so the run can be inspected and replayed exactly (docs/architecture/04 §5).
"""

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from flowcore.modules.executions.dag import CompiledDag
from flowcore.modules.expressions import ExpressionError
from flowcore.modules.nodes.base import MAIN_PORT, ErrorKind, Item, NodeError, NodeResult
from flowcore.modules.nodes.templating import render_config


@dataclass(frozen=True, slots=True)
class ExecutionContext:
    id: uuid.UUID
    input: dict[str, Any]


@dataclass(frozen=True, slots=True)
class NodeInput:
    items: list[Item]
    config: dict[str, Any]
    # Items per input port; only kept for nodes with more than one input port.
    ports: dict[str, list[Item]] | None = None

    def dump(self) -> dict[str, Any]:
        data: dict[str, Any] = {"items": self.items, "config": self.config}
        if self.ports is not None:
            data["ports"] = self.ports
        return data

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> "NodeInput":
        return cls(items=data["items"], config=data["config"], ports=data.get("ports"))


def contains_nul(value: Any) -> bool:
    """Whether a NUL character occurs in any string or key of a JSON value.

    JSON allows it, but PostgreSQL ``jsonb`` refuses ``\\u0000``: such a value cannot be
    stored, so it is rejected before it reaches the database.
    """
    match value:
        case str():
            return "\x00" in value
        case dict():
            return any(contains_nul(k) or contains_nul(v) for k, v in value.items())
        case list():
            return any(contains_nul(v) for v in value)
        case _:
            return False


def _ensure_storable(value: Any, what: str) -> None:
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise NodeError(f"{what} is not valid JSON: {exc}") from exc
    if contains_nul(value):
        raise NodeError(f"{what} contains a NUL character (\\u0000), which cannot be stored")


def ensure_items(value: Any, where: str) -> list[Item]:
    """Check that ``value`` is a list of storable JSON objects; raises a permanent
    ``NodeError``."""
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise NodeError(f"{where} must be a list of JSON objects")
    _ensure_storable(value, where)
    return value


def dump_result(result: NodeResult, output_ports: tuple[str, ...]) -> dict[str, Any]:
    """Validate a node's result against its declared ports and turn it into JSON."""
    unknown = sorted(set(result.outputs) - set(output_ports))
    if unknown:
        raise NodeError(f"Node produced items on undeclared port(s): {', '.join(unknown)}")
    ports = {
        port: ensure_items(items, f"Output port {port!r}") for port, items in result.outputs.items()
    }
    _ensure_storable(result.metadata, "Node metadata")
    return {"ports": ports, "metadata": result.metadata}


def load_result(data: Mapping[str, Any]) -> NodeResult:
    return NodeResult(outputs=dict(data["ports"]), metadata=dict(data.get("metadata", {})))


def primary_items(result: NodeResult) -> list[Item]:
    """The items of the main port, else of the first port that has any."""
    if result.outputs.get(MAIN_PORT):
        return result.outputs[MAIN_PORT]
    return next((items for items in result.outputs.values() if items), [])


def active_ports(result: NodeResult) -> set[str]:
    return {port for port, items in result.outputs.items() if items}


def gather_items(
    dag: CompiledDag,
    node_id: str,
    results: Mapping[str, NodeResult],
    execution: ExecutionContext,
) -> list[Item]:
    """Input items of a node, given the results of the nodes that succeeded so far."""
    if node_id == dag.trigger:
        # No payload means no items, so a trigger can fall back to its sample items.
        return [execution.input] if execution.input else []
    items: list[Item] = []
    for edge in dag.incoming[node_id]:
        source = results.get(edge.source)
        if source is not None:
            items.extend(source.outputs.get(edge.source_port, []))
    return items


def gather_ports(
    dag: CompiledDag, node_id: str, results: Mapping[str, NodeResult]
) -> dict[str, list[Item]]:
    """Input items per input port of the node, each port's edges in edge order."""
    ports: dict[str, list[Item]] = {port: [] for port in dag.nodes[node_id].node_class.input_ports}
    for edge in dag.incoming[node_id]:
        source = results.get(edge.source)
        if source is not None:
            ports[edge.target_port].extend(source.outputs.get(edge.source_port, []))
    return ports


def has_active_input(dag: CompiledDag, node_id: str, results: Mapping[str, NodeResult]) -> bool:
    """Whether any incoming edge carries items (false means the node is skipped)."""
    return node_id == dag.trigger or any(
        edge.source in results and edge.source_port in active_ports(results[edge.source])
        for edge in dag.incoming[node_id]
    )


def build_scope(
    dag: CompiledDag,
    node_id: str,
    results: Mapping[str, NodeResult],
    items: list[Item],
    execution: ExecutionContext,
) -> dict[str, Any]:
    """Variables visible to a node's expressions: only its ancestors' results.

    ``$node.<id>.output`` is the first primary item, ``.items`` all primary items,
    ``.ports.<port>`` the items of one port and ``.metadata`` the run's metadata.
    """
    nodes: dict[str, Any] = {}
    for ancestor in dag.ancestors[node_id]:
        result = results.get(ancestor)
        if result is None:
            continue  # skipped: its expressions read as null
        primary = primary_items(result)
        nodes[ancestor] = {
            "output": primary[0] if primary else None,
            "items": primary,
            "ports": result.outputs,
            "metadata": result.metadata,
        }
    return {
        "node": nodes,
        "input": {"items": items, "item": items[0] if items else None},
        "execution": {"id": str(execution.id), "input": execution.input},
    }


def prepare_input(
    dag: CompiledDag,
    node_id: str,
    results: Mapping[str, NodeResult],
    execution: ExecutionContext,
) -> NodeInput:
    """Gather a node's items and resolve its config; expression errors are user errors."""
    ports: dict[str, list[Item]] | None = None
    if len(dag.nodes[node_id].node_class.input_ports) > 1:
        ports = gather_ports(dag, node_id, results)
        items = [item for port_items in ports.values() for item in port_items]
    else:
        items = gather_items(dag, node_id, results, execution)
    scope = build_scope(dag, node_id, results, items, execution)
    try:
        config = render_config(dag.nodes[node_id].node_class, dag.nodes[node_id].spec.config, scope)
    except ExpressionError as exc:
        raise NodeError(
            f"Cannot resolve config of {node_id!r}: {exc}", kind=ErrorKind.USER
        ) from exc
    return NodeInput(items=items, config=config, ports=ports)
