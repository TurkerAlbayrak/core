import itertools
from typing import Any

import pytest
from pydantic import BaseModel

from flowcore.modules.nodes.base import (
    EmptyConfig,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeResult,
)
from flowcore.modules.nodes.builtin import BUILTIN_NODES
from flowcore.modules.nodes.registry import NodeRegistry
from flowcore.modules.workflows.definition import WorkflowDefinition
from flowcore.modules.workflows.validation import ValidationResult, validate_definition


class Order(BaseModel):
    order_id: int
    total: float


class Invoice(BaseModel):
    invoice_id: int


class _Base(Node[EmptyConfig]):
    category = NodeCategory.DATA

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        return NodeResult.main(items)


class MakeOrder(_Base):
    type = "data.make_order"
    title = "Make order"
    output_model = Order


class MakeInvoice(_Base):
    type = "data.make_invoice"
    title = "Make invoice"
    output_model = Invoice


class ShipOrder(_Base):
    type = "data.ship_order"
    title = "Ship order"
    input_model = Order


class RouteConfig(BaseModel):
    routes: list[str]


class Route(Node[RouteConfig]):
    """Has one output port per configured route."""

    type = "data.route"
    category = NodeCategory.DATA
    title = "Route"
    config_model = RouteConfig
    dynamic_outputs = True

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        return NodeResult.main(items)  # pragma: no cover - never executed here

    def outputs(self) -> tuple[str, ...]:
        return tuple(self.config.routes)


def registry() -> NodeRegistry:
    result = NodeRegistry()
    result.register_all([*BUILTIN_NODES, MakeOrder, MakeInvoice, ShipOrder, Route])
    return result


def trigger(node_id: str = "start") -> dict[str, Any]:
    return {"id": node_id, "type": "trigger.manual"}


def transform(node_id: str, **config: Any) -> dict[str, Any]:
    return {"id": node_id, "type": "data.transform", "config": config or {"set": {"x": 1}}}


def edge(source: str, target: str, **ports: str) -> dict[str, str]:
    return {"from": source, "to": target, **ports}


def check(nodes: list[dict[str, Any]], edges: list[dict[str, str]]) -> ValidationResult:
    return validate_definition({"nodes": nodes, "edges": edges}, registry())


def codes(result: ValidationResult) -> list[str]:
    return [issue.code for issue in result.issues]


EXISTS_X = {"field": "x", "operator": "exists"}

VALID: dict[str, Any] = {
    "schema_version": 1,
    "nodes": [
        trigger(),
        {
            "id": "fetch",
            "type": "integration.http_request",
            "config": {"url": "https://api.example.com/orders"},
            "retry": {"max_attempts": 3},
            "timeout_seconds": 30,
        },
        {
            "id": "check",
            "type": "logic.if",
            "config": {
                "conditions": [
                    {"field": "status", "operator": "eq", "value": "{{ $node.fetch.output.ok }}"}
                ]
            },
        },
        transform("ok", set={"result": "{{ $node.start.output.id }}"}),
        transform("failed"),
        transform("done"),
    ],
    "edges": [
        edge("start", "fetch"),
        edge("fetch", "check"),
        edge("check", "ok", from_port="true"),
        edge("check", "failed", from_port="false"),
        edge("ok", "done"),
        edge("failed", "done"),
    ],
    "ui": {"positions": {"start": [0, 0]}},
}


def test_a_valid_definition_has_no_issues() -> None:
    result = validate_definition(VALID, registry())

    assert result.issues == []
    assert result.is_valid
    assert result.definition is not None
    assert result.definition.edges[2].source_port == "true"


def test_to_document_round_trips_with_documented_keys() -> None:
    document = WorkflowDefinition.model_validate(VALID).to_document()

    assert document["edges"][0] == {
        "from": "start",
        "from_port": "main",
        "to": "fetch",
        "to_port": "main",
    }
    assert WorkflowDefinition.model_validate(document).to_document() == document


@pytest.mark.parametrize(
    ("raw", "path"),
    [
        ([], ()),
        ({"edges": []}, ("nodes",)),
        ({"nodes": [], "schema_version": 2}, ("schema_version",)),
        ({"nodes": [{"id": "bad-id", "type": "trigger.manual"}]}, ("nodes", 0, "id")),
        ({"nodes": [{"id": "$node", "type": "trigger.manual"}]}, ("nodes", 0, "id")),
        ({"nodes": [], "edges": [{"from": "a"}]}, ("edges", 0, "to")),
        ({"nodes": [], "extra": 1}, ("extra",)),
        (
            {"nodes": [{"id": "a", "type": "x", "timeout_seconds": 0}]},
            ("nodes", 0, "timeout_seconds"),
        ),
    ],
)
def test_malformed_documents_are_rejected_before_any_check(raw: Any, path: tuple[Any]) -> None:
    result = validate_definition(raw, registry())

    assert result.definition is None
    assert not result.is_valid
    assert result.issues[0].code == "definition.invalid"
    assert result.issues[0].path == path


def test_duplicate_ids_and_unknown_types() -> None:
    result = check([trigger(), trigger(), {"id": "x", "type": "data.nope"}], [])

    assert [(i.code, i.path) for i in result.issues] == [
        ("node.duplicate_id", ("nodes", 1, "id")),
        ("node.unknown_type", ("nodes", 2, "type")),
    ]


def test_config_schema_errors_point_into_the_config() -> None:
    result = check(
        [trigger(), {"id": "fetch", "type": "integration.http_request", "config": {}}],
        [edge("start", "fetch")],
    )

    assert [(i.code, i.path, i.node_id) for i in result.issues] == [
        ("node.invalid_config", ("nodes", 1, "config", "url"), "fetch")
    ]


def test_node_level_checks_are_included() -> None:
    result = check([trigger(), transform("t")], [edge("start", "t")])
    result_empty = check([trigger(), {"id": "t", "type": "data.transform"}], [edge("start", "t")])

    assert codes(result) == []
    assert [(i.code, i.path) for i in result_empty.issues] == [
        ("config.empty", ("nodes", 1, "config"))
    ]


@pytest.mark.parametrize(
    ("nodes", "expected"),
    [
        ([transform("t")], ["workflow.no_trigger", "node.not_connected"]),
        ([trigger("a"), trigger("b")], ["workflow.multiple_triggers"]),
    ],
)
def test_exactly_one_trigger(nodes: list[dict[str, Any]], expected: list[str]) -> None:
    assert codes(check(nodes, [])) == expected


def test_edges_must_use_existing_nodes_and_ports() -> None:
    result = check(
        [
            trigger(),
            {"id": "if_", "type": "logic.if", "config": {"conditions": [EXISTS_X]}},
            transform("t"),
        ],
        [
            edge("start", "if_"),
            edge("if_", "t", from_port="main"),
            edge("if_", "ghost", from_port="true"),
            edge("t", "start"),
            edge("start", "t", to_port="extra"),
            edge("if_", "t", from_port="true"),
        ],
    )

    assert [(i.code, i.path) for i in result.issues] == [
        ("edge.unknown_port", ("edges", 1, "from_port")),
        ("edge.unknown_node", ("edges", 2, "to")),
        ("edge.unknown_port", ("edges", 3, "to_port")),
        ("edge.unknown_port", ("edges", 4, "to_port")),
    ]
    assert "cannot have incoming edges" in result.issues[2].message


def test_duplicate_edges_are_reported_once() -> None:
    result = check([trigger(), transform("t")], [edge("start", "t"), edge("start", "t")])

    assert [(i.code, i.path) for i in result.issues] == [("edge.duplicate", ("edges", 1))]


def test_edges_to_nodes_of_unknown_type_only_report_the_type() -> None:
    result = check([trigger(), {"id": "x", "type": "data.nope"}], [edge("start", "x")])

    assert codes(result) == ["node.unknown_type"]


@pytest.mark.parametrize(
    ("edges", "cycle"),
    [
        ([edge("a", "b"), edge("b", "c"), edge("c", "a")], "a → b → c → a"),
        ([edge("a", "a")], "a → a"),
        ([edge("a", "b"), edge("b", "c"), edge("c", "b")], "b → c → b"),
    ],
)
def test_cycles_are_reported_with_their_path(edges: list[dict[str, str]], cycle: str) -> None:
    nodes = [trigger(), transform("a"), transform("b"), transform("c")]

    result = check(nodes, [edge("start", "a"), *edges])

    assert codes(result) == ["workflow.cycle"]
    assert result.issues[0].message.endswith(cycle)


def test_long_chains_do_not_hit_the_recursion_limit() -> None:
    ids = [f"n{i}" for i in range(400)]
    nodes = [trigger(), *(transform(node_id) for node_id in ids)]
    edges = [edge("start", ids[0]), *(edge(a, b) for a, b in itertools.pairwise(ids))]

    assert check(nodes, edges).issues == []
    assert codes(check(nodes, [*edges, edge(ids[-1], ids[0])])) == ["workflow.cycle"]


def test_missing_connections() -> None:
    result = check(
        [trigger(), transform("a"), transform("island"), transform("b"), transform("c")],
        [edge("start", "a"), edge("island", "b")],
    )

    assert [(i.code, i.node_id) for i in result.issues] == [
        ("node.not_connected", "island"),
        ("node.unreachable", "b"),
        ("node.not_connected", "c"),
    ]


def test_item_schemas_must_be_compatible() -> None:
    nodes = [
        trigger(),
        {"id": "order", "type": "data.make_order"},
        {"id": "invoice", "type": "data.make_invoice"},
        {"id": "ship", "type": "data.ship_order"},
        {"id": "ship_any", "type": "data.ship_order"},
    ]
    result = check(
        nodes,
        [
            edge("start", "order"),
            edge("start", "invoice"),
            edge("order", "ship"),
            edge("invoice", "ship_any"),
        ],
    )

    assert [(i.code, i.path) for i in result.issues] == [("edge.incompatible_schema", ("edges", 3))]
    assert "order_id, total" in result.issues[0].message


def test_untyped_outputs_are_accepted_by_typed_inputs() -> None:
    result = check([trigger(), {"id": "ship", "type": "data.ship_order"}], [edge("start", "ship")])

    assert result.issues == []


def test_expressions_may_only_refer_to_ancestors() -> None:
    result = check(
        [
            trigger(),
            transform("a", set={"x": "{{ $node.b.output }}"}),
            transform("b", set={"list": ["{{ $node.start.output }}", "{{ $node.ghost.x }}"]}),
            transform("c", set={"plain": "$node.b is not inside braces"}),
        ],
        [edge("start", "a"), edge("start", "b"), edge("b", "c")],
    )

    assert [(i.code, i.node_id, i.path) for i in result.issues] == [
        ("expression.not_ancestor", "a", ("nodes", 1, "config", "set", "x")),
        ("expression.unknown_node", "b", ("nodes", 2, "config", "set", "list", 1)),
    ]


def test_expressions_may_only_use_known_variables() -> None:
    result = check(
        [
            trigger(),
            transform(
                "a",
                set={
                    "typo": "{{ $inptu.item }}",
                    "known": "{{ $input.x }}-{{ $execution.id }}-{{ $node.start.output }}",
                    "nested": "{{ upper($secrets.key) == $input.x }}",
                },
            ),
        ],
        [edge("start", "a")],
    )

    assert [(i.code, i.node_id, i.path) for i in result.issues] == [
        ("expression.unknown_variable", "a", ("nodes", 1, "config", "set", "typo")),
        ("expression.unknown_variable", "a", ("nodes", 1, "config", "set", "nested")),
    ]
    assert result.issues[0].message == (
        "Unknown variable $inptu (available: $execution, $input, $node)"
    )


def test_expression_syntax_is_checked_on_save() -> None:
    result = check(
        [
            trigger(),
            transform("a", set={"x": "id={{ $node.start.output.id + 1 }}"}),
            transform("b", set={"y": "{{ eval('1') }}", "z": "{{ len($node.a.items) > 0 }}"}),
        ],
        [edge("start", "a"), edge("a", "b")],
    )

    assert [(i.code, i.node_id, i.path) for i in result.issues] == [
        ("expression.invalid", "a", ("nodes", 1, "config", "set", "x")),
        ("expression.invalid", "b", ("nodes", 2, "config", "set", "y")),
    ]
    assert "Unexpected character '+'" in result.issues[0].message
    assert "unknown function 'eval'" in result.issues[1].message


def test_cycle_skips_reachability_and_expression_checks() -> None:
    result = check(
        [trigger(), transform("a", set={"x": "{{ $node.b.y }}"}), transform("b")],
        [edge("a", "b"), edge("b", "a")],
    )

    assert codes(result) == ["workflow.cycle"]


def test_configured_output_ports_are_checked() -> None:
    nodes = [trigger(), {"id": "r", "type": "data.route", "config": {"routes": ["big"]}}]
    nodes += [transform("a"), transform("b")]
    edges = [edge("start", "r"), edge("r", "a", from_port="big"), edge("r", "b", from_port="small")]
    result = check(nodes, edges)
    assert [(i.code, i.path) for i in result.issues] == [
        ("edge.unknown_port", ("edges", 2, "from_port")),
        ("node.not_connected", ("nodes", 3)),  # its only edge is the invalid one
    ]


def test_ports_of_an_invalid_config_are_not_checked() -> None:
    nodes = [trigger(), {"id": "r", "type": "data.route", "config": {}}, transform("a")]
    result = check(nodes, [edge("start", "r"), edge("r", "a", from_port="big")])
    assert codes(result) == ["node.invalid_config"]


def test_step_expressions_of_a_loop_are_left_to_the_loop() -> None:
    steps = [{"type": "data.transform", "config": {"set": {"i": "{{ $loop.index }}"}}}]
    nodes = [trigger(), {"id": "each", "type": "logic.loop", "config": {"steps": steps}}]
    assert codes(check(nodes, [edge("start", "each")])) == []

    steps[0]["config"] = {"set": {"x": "{{ $node.start.output }}"}}
    result = check(nodes, [edge("start", "each")])
    assert [(i.code, i.path) for i in result.issues] == [
        ("expression.unknown_variable", ("nodes", 1, "config", "steps", 0, "config", "set", "x"))
    ]
