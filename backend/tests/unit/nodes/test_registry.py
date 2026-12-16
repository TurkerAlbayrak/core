from importlib.metadata import EntryPoint

import pytest

from flowcore.modules.nodes.base import (
    EmptyConfig,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeResult,
)
from flowcore.modules.nodes.registry import NodeRegistry, UnknownNodeTypeError


class EchoNode(Node[EmptyConfig]):
    type = "data.echo"
    category = NodeCategory.DATA
    title = "Echo"

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        return NodeResult.main(items)


class OtherEchoNode(EchoNode):
    pass


def register_plugin(registry: NodeRegistry) -> None:
    """A plugin hook that registers its nodes itself."""

    class PluginNode(EchoNode):
        type = "data.plugin_echo"

    registry.register(PluginNode)


NOT_A_NODE = 42


def entry(name: str, value: str) -> EntryPoint:
    return EntryPoint(name=name, value=value, group="flowcore.nodes")


def test_register_and_look_up() -> None:
    registry = NodeRegistry()

    assert registry.register(EchoNode) is EchoNode

    assert registry.get("data.echo") is EchoNode
    assert registry.require("data.echo") is EchoNode
    assert "data.echo" in registry
    assert len(registry) == 1
    assert registry.get("data.missing") is None


def test_require_unknown_type_raises_not_found() -> None:
    with pytest.raises(UnknownNodeTypeError) as caught:
        NodeRegistry().require("data.missing")

    assert caught.value.status_code == 404
    assert caught.value.code == "node.unknown_type"


def test_registering_the_same_class_twice_is_idempotent() -> None:
    registry = NodeRegistry()
    registry.register_all([EchoNode, EchoNode])

    assert registry.all() == [EchoNode]


def test_a_type_name_cannot_be_taken_twice() -> None:
    registry = NodeRegistry()
    registry.register(EchoNode)

    with pytest.raises(ValueError, match="already registered"):
        registry.register(OtherEchoNode)


@pytest.mark.parametrize("name", ["echo", "Data.echo", "data.echo.more", "data.", ""])
def test_type_name_must_be_category_dot_name(name: str) -> None:
    node_class = type("Bad", (EchoNode,), {"type": name})

    with pytest.raises(ValueError, match=r"category\.name"):
        NodeRegistry().register(node_class)


def test_type_prefix_must_match_category() -> None:
    node_class = type("Bad", (EchoNode,), {"type": "logic.echo"})

    with pytest.raises(ValueError, match="must match category"):
        NodeRegistry().register(node_class)


def test_all_is_sorted_by_type() -> None:
    registry = NodeRegistry()
    second = type("Zeta", (EchoNode,), {"type": "data.zeta"})
    first = type("Alpha", (EchoNode,), {"type": "data.alpha"})
    registry.register_all([second, first])

    assert [node.type for node in registry.all()] == ["data.alpha", "data.zeta"]


def test_entry_points_register_node_classes_and_hooks() -> None:
    registry = NodeRegistry()

    registry.load_entry_points(
        [
            entry("echo", "tests.unit.nodes.test_registry:EchoNode"),
            entry("hook", "tests.unit.nodes.test_registry:register_plugin"),
        ]
    )

    assert "data.echo" in registry
    assert "data.plugin_echo" in registry


def test_broken_plugins_are_skipped() -> None:
    registry = NodeRegistry()

    registry.load_entry_points(
        [
            entry("missing", "tests.unit.nodes.no_such_module:Node"),
            entry("not-callable", "tests.unit.nodes.test_registry:NOT_A_NODE"),
            entry("echo", "tests.unit.nodes.test_registry:EchoNode"),
        ]
    )

    assert [node.type for node in registry.all()] == ["data.echo"]
