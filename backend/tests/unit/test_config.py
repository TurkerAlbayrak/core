import pytest

from flowcore.config import Environment, Settings


def test_reads_prefixed_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLOWCORE_ENVIRONMENT", "production")
    monkeypatch.setenv("FLOWCORE_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("FLOWCORE_REDIS_URL", "redis://cache:6379/1")
    monkeypatch.setenv("FLOWCORE_JWT_SECRET", "x" * 32)

    settings = Settings(_env_file=None)

    assert settings.environment is Environment.PRODUCTION
    assert settings.log_level == "DEBUG"
    assert settings.redis_url == "redis://cache:6379/1"


@pytest.mark.parametrize(
    ("environment", "log_json", "expected"),
    [
        (Environment.LOCAL, None, False),
        (Environment.TEST, None, True),
        (Environment.TEST, False, False),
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


def test_production_requires_a_real_jwt_secret() -> None:
    with pytest.raises(ValueError, match="FLOWCORE_JWT_SECRET"):
        Settings(_env_file=None, environment=Environment.PRODUCTION)
    with pytest.raises(ValueError, match="FLOWCORE_JWT_SECRET"):
        Settings(_env_file=None, environment=Environment.PRODUCTION, jwt_secret="too-short")

    settings = Settings(_env_file=None, environment=Environment.PRODUCTION, jwt_secret="x" * 32)

    assert settings.jwt_secret.get_secret_value() == "x" * 32


def test_jwt_secret_is_hidden_from_repr() -> None:
    settings = Settings(_env_file=None, jwt_secret="x" * 32)

    assert "x" * 32 not in repr(settings)
