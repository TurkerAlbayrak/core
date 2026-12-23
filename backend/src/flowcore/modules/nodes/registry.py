"""Registry of node types.

Built-in nodes are registered explicitly. Other packages add nodes without touching the
core by exposing an entry point in the ``flowcore.nodes`` group that points either to a
``Node`` subclass or to a callable taking the registry::

    [project.entry-points."flowcore.nodes"]
    slack = "flowcore_slack:SlackMessageNode"
"""

import re
from collections.abc import Callable, Iterable
from functools import lru_cache
from importlib.metadata import EntryPoint, entry_points
from typing import Any

from flowcore.core.errors import NotFoundError
from flowcore.core.logging import get_logger
from flowcore.modules.nodes.base import Node
from flowcore.modules.nodes.builtin import BUILTIN_NODES

logger = get_logger(__name__)

ENTRY_POINT_GROUP = "flowcore.nodes"
_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9]*\.[a-z][a-z0-9_]*$")

type NodeClass = type[Node[Any]]


class UnknownNodeTypeError(NotFoundError):
    code = "node.unknown_type"
    message = "Unknown node type"


class NodeRegistry:
    def __init__(self) -> None:
        self._types: dict[str, NodeClass] = {}

    def register[C: NodeClass](self, node_class: C) -> C:
        """Add a node type. Usable as a class decorator."""
        name = getattr(node_class, "type", None)
        if not isinstance(name, str) or not _TYPE_PATTERN.match(name):
            raise ValueError(f"{node_class.__name__}: type must look like 'category.name'")
        if name.split(".", 1)[0] != node_class.category:
            raise ValueError(f"{name}: type prefix must match category {node_class.category!r}")
        existing = self._types.get(name)
        if existing is not None and existing is not node_class:
            raise ValueError(f"Node type {name!r} is already registered")
        self._types[name] = node_class
        return node_class

    def register_all(self, node_classes: Iterable[NodeClass]) -> None:
        for node_class in node_classes:
            self.register(node_class)

    def get(self, name: str) -> NodeClass | None:
        return self._types.get(name)

    def require(self, name: str) -> NodeClass:
        node_class = self._types.get(name)
        if node_class is None:
            raise UnknownNodeTypeError(f"Unknown node type {name!r}")
        return node_class

    def all(self) -> list[NodeClass]:
        return [self._types[name] for name in sorted(self._types)]

    def __contains__(self, name: object) -> bool:
        return name in self._types

    def __len__(self) -> int:
        return len(self._types)

    def load_entry_points(self, entries: Iterable[EntryPoint] | None = None) -> None:
        """Register plugin nodes. A broken plugin is logged and skipped, never fatal."""
        for entry in entries if entries is not None else entry_points(group=ENTRY_POINT_GROUP):
            try:
                target = entry.load()
                if isinstance(target, type) and issubclass(target, Node):
                    self.register(target)
                elif callable(target):
                    hook: Callable[[NodeRegistry], object] = target
                    hook(self)
                else:
                    raise TypeError("entry point must be a Node subclass or a callable")
            except Exception:
                logger.exception("node_plugin_failed", entry_point=entry.name, value=entry.value)


@lru_cache(maxsize=1)
def get_registry() -> NodeRegistry:
    """The process-wide registry: built-in nodes plus installed plugins."""
    registry = NodeRegistry()
    registry.register_all(BUILTIN_NODES)
    registry.load_entry_points()
    return registry
