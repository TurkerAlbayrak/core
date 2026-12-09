import json
import logging

import pytest
import structlog

from flowcore.core.logging import configure_logging, get_logger


def test_json_logs_include_bound_context(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    structlog.contextvars.bind_contextvars(request_id="req-1")
    try:
        get_logger("test").info("hello", answer=42)
    finally:
        structlog.contextvars.clear_contextvars()

    record = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert record["event"] == "hello"
    assert record["answer"] == 42
    assert record["request_id"] == "req-1"
    assert record["level"] == "info"
    assert "timestamp" in record


def test_stdlib_logs_use_structlog_format(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)

    logging.getLogger("uvicorn.error").warning("from stdlib")

    record = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert record["event"] == "from stdlib"
    assert record["logger"] == "uvicorn.error"
    assert record["level"] == "warning"


def test_level_filters_lower_records(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("WARNING", json=True)

    get_logger("test").info("hidden")

    assert capsys.readouterr().out == ""
