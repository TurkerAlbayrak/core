import pytest

from flowcore.config import Environment, Settings


def test_reads_prefixed_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLOWCORE_ENVIRONMENT", "production")
    monkeypatch.setenv("FLOWCORE_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("FLOWCORE_REDIS_URL", "redis://cache:6379/1")

    settings = Settings(_env_file=None)

    assert settings.environment is Environment.PRODUCTION
    assert settings.log_level == "DEBUG"
    assert settings.redis_url == "redis://cache:6379/1"


@pytest.mark.parametrize(
    ("environment", "log_json", "expected"),
    [
        (Environment.LOCAL, None, False),
        (Environment.PRODUCTION, None, True),
        (Environment.PRODUCTION, False, False),
        (Environment.LOCAL, True, True),
    ],
)
def test_json_logs_default_depends_on_environment(
    environment: Environment, log_json: bool | None, expected: bool
) -> None:
    settings = Settings(_env_file=None, environment=environment, log_json=log_json)

    assert settings.use_json_logs is expected


def test_rejects_unknown_log_level() -> None:
    with pytest.raises(ValueError, match="log_level"):
        Settings(_env_file=None, log_level="VERBOSE")
