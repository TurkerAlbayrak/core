import uuid

import pytest

from flowcore.core.db import new_id
from flowcore.core.errors import BadRequestError
from flowcore.core.pagination import decode_cursor, encode_cursor
from flowcore.core.responses import Envelope, Meta


def test_cursor_round_trip_is_url_safe() -> None:
    value = new_id()

    token = encode_cursor(value)

    assert decode_cursor(token) == value
    assert "=" not in token
    assert len(token) == 22


@pytest.mark.parametrize("token", ["", "abc", "!!!!", encode_cursor(uuid.uuid4()) + "AA"])
def test_invalid_cursor_raises_bad_request(token: str) -> None:
    with pytest.raises(BadRequestError) as exc_info:
        decode_cursor(token)

    assert exc_info.value.code == "pagination.invalid_cursor"
    assert exc_info.value.status_code == 400


def test_new_ids_are_uuid7_and_time_ordered() -> None:
    ids = [new_id() for _ in range(100)]

    assert all(value.version == 7 for value in ids)
    assert ids == sorted(ids)


def test_envelope_serializes_data_and_meta() -> None:
    assert Envelope(data=[1, 2]).model_dump() == {"data": [1, 2], "meta": {"next_cursor": None}}
    assert Envelope(data={"a": 1}, meta=Meta(next_cursor="abc")).model_dump(mode="json") == {
        "data": {"a": 1},
        "meta": {"next_cursor": "abc"},
    }
