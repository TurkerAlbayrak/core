"""Small valid workflow definitions shared by tests."""

from typing import Any


def simple_definition(value: int = 1) -> dict[str, Any]:
    """Manual trigger → transform that sets ``x`` to ``value``."""
    return {
        "nodes": [
            {"id": "start", "type": "trigger.manual"},
            {"id": "shape", "type": "data.transform", "config": {"set": {"x": value}}},
        ],
        "edges": [{"from": "start", "to": "shape"}],
    }


def cyclic_definition() -> dict[str, Any]:
    definition = simple_definition()
    definition["nodes"].append(
        {"id": "loop", "type": "data.transform", "config": {"remove": ["x"]}}
    )
    definition["edges"] += [{"from": "shape", "to": "loop"}, {"from": "loop", "to": "shape"}]
    return definition
