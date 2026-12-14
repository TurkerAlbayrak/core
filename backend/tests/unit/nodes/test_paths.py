from typing import Any

import pytest

from flowcore.modules.nodes.paths import MISSING, delete_path, get_path, set_path

DATA: dict[str, Any] = {"a": {"b": [10, {"c": 3}]}, "flag": False}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("a.b.0", 10),
        ("a.b.1.c", 3),
        ("flag", False),
        ("a.missing", MISSING),
        ("a.b.9", MISSING),
        ("a.b.x", MISSING),
        ("flag.deeper", MISSING),
    ],
)
def test_get_path(path: str, expected: Any) -> None:
    assert get_path(DATA, path) == expected


@pytest.mark.parametrize("path", ["", "a..b", ".a", "a."])
def test_invalid_paths_are_rejected(path: str) -> None:
    with pytest.raises(ValueError, match="Invalid path"):
        get_path(DATA, path)


def test_set_path_creates_intermediate_objects() -> None:
    data: dict[str, Any] = {}

    set_path(data, "a.b.c", 1)

    assert data == {"a": {"b": {"c": 1}}}


def test_set_path_writes_into_existing_lists() -> None:
    data: dict[str, Any] = {"rows": [{"id": 1}, {"id": 2}]}

    set_path(data, "rows.1.id", 20)
    set_path(data, "rows.0", "first")

    assert data == {"rows": ["first", {"id": 20}]}


@pytest.mark.parametrize("path", ["flag.x", "rows.5", "rows.x"])
def test_set_path_refuses_to_overwrite_scalars_or_grow_lists(path: str) -> None:
    data: dict[str, Any] = {"flag": True, "rows": [1]}

    with pytest.raises(ValueError, match="Cannot set"):
        set_path(data, path, 1)


def test_delete_path_ignores_missing_keys() -> None:
    data: dict[str, Any] = {"a": {"b": 1, "c": 2}}

    delete_path(data, "a.b")
    delete_path(data, "a.zzz")
    delete_path(data, "x.y")

    assert data == {"a": {"c": 2}}
