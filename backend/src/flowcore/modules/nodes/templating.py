"""Resolving the ``{{ }}`` expressions of a node config."""

from typing import Any

from flowcore.modules.expressions import render
from flowcore.modules.nodes.base import Node


def render_config(
    node_class: type[Node[Any]], config: dict[str, Any], scope: dict[str, Any]
) -> dict[str, Any]:
    """Resolve every expression except those in the node's ``raw_config_fields``.

    Raises :class:`~flowcore.modules.expressions.ExpressionError`.
    """
    raw = node_class.raw_config_fields
    return {key: value if key in raw else render(value, scope) for key, value in config.items()}
