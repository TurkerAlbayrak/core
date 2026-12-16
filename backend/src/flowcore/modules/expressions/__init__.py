"""The restricted ``{{ }}`` expression language used in node configs (ADR-0008).

Kept apart from the engine so that workflow validation can check expressions when a
workflow is saved, and the engine can resolve them when a node runs, without either
module depending on the other.
"""

from flowcore.modules.expressions.evaluator import (
    Scope,
    evaluate,
    find_templates,
    render,
    render_string,
)
from flowcore.modules.expressions.parser import (
    ExpressionError,
    node_references,
    parse,
    variables,
)

# The variables the engine puts in scope when it resolves a node's config.
VARIABLES = frozenset({"node", "input", "execution"})

__all__ = [
    "VARIABLES",
    "ExpressionError",
    "Scope",
    "evaluate",
    "find_templates",
    "node_references",
    "parse",
    "render",
    "render_string",
    "variables",
]
