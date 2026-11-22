"""Unit tests for environment configuration."""

import os

import pytest

from config import Environment, Settings, apply_tracing_env, get_settings


def test_defaults_to_development() -> None:
    settings = Settings()
    assert settings.environment is Environment.DEVELOPMENT
    assert settings.is_production is False


def test_reads_environment_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    # Production requires a token; see test_production_requires_api_token.
    monkeypatch.setenv("API_TOKEN", "a-token")
    settings = Settings()
    assert settings.environment is Environment.PRODUCTION
    assert settings.is_production is True


def test_rejects_unknown_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "qa")
    with pytest.raises(ValueError):
        Settings()


def test_production_requires_api_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """A production deploy missing its token must fail at startup rather than
    coming up and returning 500 on every authenticated request."""
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("API_TOKEN", "")
    with pytest.raises(ValueError, match="API_TOKEN"):
        Settings()


def test_production_rejects_unauthenticated_access(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("API_TOKEN", "a-token")
    monkeypatch.setenv("ALLOW_UNAUTHENTICATED", "true")
    with pytest.raises(ValueError, match="ALLOW_UNAUTHENTICATED"):
        Settings()


def test_development_allows_missing_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """The invariants are production-only; local runs must stay frictionless."""
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("API_TOKEN", "")
    monkeypatch.setenv("ALLOW_UNAUTHENTICATED", "true")
    assert Settings().ALLOW_UNAUTHENTICATED is True


def test_get_settings_is_cached() -> None:
    """Settings construction reads and parses .env from disk, so the auth
    dependency and the middleware must not rebuild it per request."""
    assert get_settings() is get_settings()


def test_tracing_disabled_is_written_explicitly() -> None:
    """An inherited LANGSMITH_TRACING=true in the container environment must
    not survive a config that has tracing switched off."""
    env: dict[str, str] = {"LANGSMITH_TRACING": "true", "LANGSMITH_API_KEY": "stale"}

    apply_tracing_env(Settings(LANGSMITH_TRACING=False), env=env)

    assert env["LANGSMITH_TRACING"] == "false"


def test_tracing_enabled_exports_only_configured_values() -> None:
    env: dict[str, str] = {}

    apply_tracing_env(
        Settings(
            LANGSMITH_TRACING=True,
            LANGSMITH_API_KEY="key-123",
            LANGSMITH_PROJECT="",
        ),
        env=env,
    )

    assert env["LANGSMITH_TRACING"] == "true"
    assert env["LANGSMITH_API_KEY"] == "key-123"
    # Empty values are not exported, so a blank setting can't clobber a value
    # the platform already provided.
    assert "LANGSMITH_PROJECT" not in env


def test_apply_tracing_env_does_not_touch_the_process_environment() -> None:
    """Regression: this used to write to os.environ unconditionally, which
    switched tracing on for the whole test session."""
    before = os.environ.get("LANGSMITH_TRACING")

    apply_tracing_env(Settings(LANGSMITH_TRACING=True, LANGSMITH_API_KEY="k"), env={})

    assert os.environ.get("LANGSMITH_TRACING") == before


def test_suite_does_not_read_the_local_dotenv() -> None:
    """The _ignore_dotenv fixture must actually be in effect.

    Without it, settings-dependent tests pass or fail based on a gitignored
    file, so CI and a developer's machine can disagree.
    """
    assert Settings.model_config["env_file"] is None
