"""Checks a workflow definition before it is saved or run.

Every problem is reported, not just the first, so an editor can show them all at once.
Rules (docs/implementation_plan.md §6):

- node ids are unique and their types are registered
- each config matches its node's config schema and the node's own checks
- exactly one trigger node
- edges connect existing nodes through existing ports, without duplicates
- no cycles
- every node that takes input has an incoming edge and is reachable from the trigger
- connected nodes agree on item schemas when both declare one
- ``{{ $node.<id> }}`` expressions refer only to ancestor nodes
"""

from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from flowcore.modules.expressions import (
    VARIABLES,
    ExpressionError,
    find_templates,
    node_references,
    parse,
    variables,
)
from flowcore.modules.nodes.base import Node, NodeCategory, ValidationIssue
from flowcore.modules.nodes.registry import NodeClass, NodeRegistry
from flowcore.modules.workflows.definition import EdgeSpec, WorkflowDefinition

type Path = tuple[str | int, ...]


@dataclass(slots=True)
class ValidationResult:
    definition: WorkflowDefinition | None
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return self.definition is not None and not self.issues


def _schema_issues(exc: ValidationError, prefix: Path, code: str) -> list[ValidationIssue]:
    return [
        ValidationIssue(code=code, message=error["msg"], path=(*prefix, *error["loc"]))
        for error in exc.errors(include_url=False)
    ]


def validate_definition(raw: Any, registry: NodeRegistry) -> ValidationResult:
    """Parse and check ``raw``. ``definition`` is ``None`` if the document is malformed."""
    try:
        definition = WorkflowDefinition.model_validate(raw)
    except ValidationError as exc:
        return ValidationResult(None, _schema_issues(exc, (), "definition.invalid"))
    return ValidationResult(definition, _Checker(definition, registry).run())


class _Checker:
    def __init__(self, definition: WorkflowDefinition, registry: NodeRegistry) -> None:
        self.definition = definition
        self.registry = registry
        self.issues: list[ValidationIssue] = []
        self.index: dict[str, int] = {}  # node id → position of its first occurrence
        self.classes: dict[str, NodeClass] = {}  # only nodes whose type is registered
        self.instances: dict[str, Node[Any]] = {}  # only nodes whose config is valid
        self.edges: dict[int, EdgeSpec] = {}  # edges that passed the edge checks, by position

    def add(self, code: str, message: str, path: Path, node_id: str | None = None) -> None:
        self.issues.append(ValidationIssue(code, message, path, node_id))

    def run(self) -> list[ValidationIssue]:
        self.check_nodes()
        self.check_trigger()
        self.check_edges()
        cycle = self.find_cycle()
        if cycle:
            self.add(
                "workflow.cycle",
                "Workflow contains a cycle: " + " → ".join(cycle),
                ("edges",),
                cycle[0],
            )
        else:
            # Reachability and ancestry are only meaningful on an acyclic graph.
            self.check_connections()
            self.check_expressions()
        self.check_item_schemas()
        return self.issues

    # --- Nodes ---------------------------------------------------------------------------

    def check_nodes(self) -> None:
        for i, node in enumerate(self.definition.nodes):
            if node.id in self.index:
                self.add("node.duplicate_id", f"Duplicate node id {node.id!r}", ("nodes", i, "id"))
                continue
            self.index[node.id] = i
            node_class = self.registry.get(node.type)
            if node_class is None:
                self.add(
                    "node.unknown_type",
                    f"Unknown node type {node.type!r}",
                    ("nodes", i, "type"),
                    node.id,
                )
                continue
            self.classes[node.id] = node_class
            self.check_config(i, node.id, node_class, node.config)

    def check_config(
        self, i: int, node_id: str, node_class: NodeClass, config: dict[str, Any]
    ) -> None:
        prefix: Path = ("nodes", i, "config")
        try:
            instance = node_class.from_config(config)
        except ValidationError as exc:
            for issue in _schema_issues(exc, prefix, "node.invalid_config"):
                self.add(issue.code, issue.message, issue.path, node_id)
            return
        self.instances[node_id] = instance
        for issue in instance.validate():
            self.add(issue.code, issue.message, (*prefix, *issue.path), node_id)

    def check_trigger(self) -> None:
        triggers = [
            node_id for node_id, cls in self.classes.items() if cls.category is NodeCategory.TRIGGER
        ]
        if not triggers:
            self.add("workflow.no_trigger", "Workflow needs exactly one trigger node", ("nodes",))
        for extra in triggers[1:]:
            self.add(
                "workflow.multiple_triggers",
                "Workflow needs exactly one trigger node",
                ("nodes", self.index[extra]),
                extra,
            )

    # --- Edges ---------------------------------------------------------------------------

    def check_edges(self) -> None:
        seen: set[tuple[str, str, str, str]] = set()
        for j, edge in enumerate(self.definition.edges):
            before = len(self.issues)
            self.check_endpoint(j, edge.source, edge.source_port, outgoing=True)
            self.check_endpoint(j, edge.target, edge.target_port, outgoing=False)
            key = (edge.source, edge.source_port, edge.target, edge.target_port)
            if key in seen:
                self.add("edge.duplicate", "Duplicate edge", ("edges", j))
            seen.add(key)
            if len(self.issues) == before:
                self.edges[j] = edge

    def check_endpoint(self, j: int, node_id: str, port: str, *, outgoing: bool) -> None:
        side, port_key = ("from", "from_port") if outgoing else ("to", "to_port")
        if node_id not in self.index:
            self.add("edge.unknown_node", f"No node with id {node_id!r}", ("edges", j, side))
            return
        node_class = self.classes.get(node_id)
        if node_class is None:
            return  # unknown type, already reported
        if outgoing and node_class.dynamic_outputs:
            instance = self.instances.get(node_id)
            if instance is None:
                return  # its ports depend on a config that is already reported invalid
            ports = instance.outputs()
        else:
            ports = node_class.output_ports if outgoing else node_class.input_ports
        if port in ports:
            return
        if not ports:
            message = f"{node_class.title} node {node_id!r} cannot have incoming edges"
        else:
            kind = "output" if outgoing else "input"
            message = f"Node {node_id!r} has no {kind} port {port!r} (ports: {', '.join(ports)})"
        self.add("edge.unknown_port", message, ("edges", j, port_key), node_id)

    def successors(self) -> dict[str, list[str]]:
        graph: dict[str, list[str]] = {node_id: [] for node_id in self.index}
        for edge in self.edges.values():
            graph[edge.source].append(edge.target)
        return graph

    def find_cycle(self) -> list[str] | None:
        """One cycle as ``[a, b, …, a]``, found by an iterative depth-first search."""
        graph = self.successors()
        done: set[str] = set()
        for start in graph:
            if start in done:
                continue
            path = [start]
            on_path = {start}
            stack: list[Iterator[str]] = [iter(graph[start])]
            while stack:
                child = next(stack[-1], None)
                if child is None:
                    stack.pop()
                    finished = path.pop()
                    on_path.discard(finished)
                    done.add(finished)
                elif child in on_path:
                    return [*path[path.index(child) :], child]
                elif child not in done:
                    path.append(child)
                    on_path.add(child)
                    stack.append(iter(graph[child]))
        return None

    # --- Connections ---------------------------------------------------------------------

    def check_connections(self) -> None:
        graph = self.successors()
        has_input = {edge.target for edge in self.edges.values()}
        reached: set[str] = set()
        triggers = [n for n, cls in self.classes.items() if cls.category is NodeCategory.TRIGGER]
        queue = deque(triggers)
        while queue:
            node_id = queue.popleft()
            if node_id not in reached:
                reached.add(node_id)
                queue.extend(graph[node_id])

        for node_id, node_class in self.classes.items():
            path: Path = ("nodes", self.index[node_id])
            if not node_class.input_ports or node_id in reached:
                continue
            if node_id not in has_input:
                self.add(
                    "node.not_connected", f"Node {node_id!r} has no incoming edge", path, node_id
                )
            elif triggers:
                self.add(
                    "node.unreachable",
                    f"Node {node_id!r} cannot be reached from the trigger",
                    path,
                    node_id,
                )

    def check_item_schemas(self) -> None:
        for j, edge in self.edges.items():
            source = self.classes.get(edge.source)
            target = self.classes.get(edge.target)
            if source is None or target is None:
                continue
            if source.output_model is None or target.input_model is None:
                continue  # at least one side accepts or produces any shape
            required = target.input_model.model_json_schema().get("required", [])
            produced = source.output_model.model_json_schema().get("properties", {})
            missing = [name for name in required if name not in produced]
            if missing:
                self.add(
                    "edge.incompatible_schema",
                    f"{edge.target!r} needs field(s) {', '.join(missing)} "
                    f"that {edge.source!r} does not produce",
                    ("edges", j),
                    edge.target,
                )

    # --- Expressions ---------------------------------------------------------------------

    def ancestors(self) -> dict[str, set[str]]:
        parents: dict[str, set[str]] = {node_id: set() for node_id in self.index}
        for edge in self.edges.values():
            parents[edge.target].add(edge.source)
        result: dict[str, set[str]] = {}

        def visit(node_id: str) -> set[str]:
            if node_id not in result:
                found: set[str] = set()
                pending = list(parents[node_id])
                while pending:
                    parent = pending.pop()
                    if parent not in found:
                        found.add(parent)
                        pending.extend(parents[parent])
                result[node_id] = found
            return result[node_id]

        for node_id in parents:
            visit(node_id)
        return result

    def check_expressions(self) -> None:
        ancestors = self.ancestors()
        for node_id, i in self.index.items():
            config = self.definition.nodes[i].config
            node_class = self.classes.get(node_id)
            if node_class is not None and node_class.raw_config_fields:
                # The node checks these itself; they use its variables, not the engine's.
                raw = node_class.raw_config_fields
                config = {key: value for key, value in config.items() if key not in raw}
            for sub_path, source in find_templates(config, ("nodes", i, "config")):
                try:
                    expression = parse(source)
                except ExpressionError as exc:
                    self.add("expression.invalid", str(exc), sub_path, node_id)
                    continue
                for name in sorted(variables(expression) - VARIABLES):
                    self.add(
                        "expression.unknown_variable",
                        f"Unknown variable ${name} (available: "
                        f"{', '.join('$' + v for v in sorted(VARIABLES))})",
                        sub_path,
                        node_id,
                    )
                referenced_ids = node_references(expression)
                for referenced in sorted(referenced_ids):
                    if referenced not in self.index:
                        self.add(
                            "expression.unknown_node",
                            f"Expression refers to unknown node {referenced!r}",
                            sub_path,
                            node_id,
                        )
                    elif referenced not in ancestors[node_id]:
                        self.add(
                            "expression.not_ancestor",
                            f"Expression refers to {referenced!r}, which does not run "
                            f"before {node_id!r}",
                            sub_path,
                            node_id,
                        )
