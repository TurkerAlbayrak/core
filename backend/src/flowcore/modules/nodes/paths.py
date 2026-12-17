"""Dotted paths into items: ``"body.orders.0.id"``.

Segments are dictionary keys; a segment made of digits indexes into a list.
"""

from typing import Annotated, Any

from pydantic import StringConstraints

FieldPath = Annotated[
    str, StringConstraints(pattern=r"^[^.]+(\.[^.]+)*$", min_length=1, max_length=200)
]
"""A dotted path as it may appear in a node config."""


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()


def _split(path: str) -> list[str]:
    segments = path.split(".")
    if not path or any(segment == "" for segment in segments):
        raise ValueError(f"Invalid path {path!r}")
    return segments


def get_path(data: Any, path: str) -> Any:
    """The value at ``path``, or ``MISSING`` if any segment does not exist."""
    current = data
    for segment in _split(path):
        if isinstance(current, dict) and segment in current:
            current = current[segment]
        elif isinstance(current, list) and segment.isdigit() and int(segment) < len(current):
            current = current[int(segment)]
        else:
            return MISSING
    return current


def set_path(data: dict[str, Any], path: str, value: Any) -> None:
    """Set ``path`` to ``value``, creating intermediate objects. Lists are not created."""
    *parents, last = _split(path)
    current: Any = data
    for segment in parents:
        child = get_path(current, segment)
        if child is MISSING and isinstance(current, dict):
            child = current[segment] = {}
        elif not isinstance(child, dict | list):
            raise ValueError(f"Cannot set {path!r}: {segment!r} is not an object or list")
        current = child
    if isinstance(current, dict):
        current[last] = value
    elif isinstance(current, list) and last.isdigit() and int(last) < len(current):
        current[int(last)] = value
    else:
        raise ValueError(f"Cannot set {path!r}")


def delete_path(data: dict[str, Any], path: str) -> None:
    """Remove the key at ``path`` if it exists."""
    *parents, last = _split(path)
    parent = get_path(data, ".".join(parents)) if parents else data
    if isinstance(parent, dict):
        parent.pop(last, None)
