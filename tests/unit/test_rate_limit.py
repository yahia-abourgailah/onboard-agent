"""Tests for the in-process rate limiter.

The limiter's state is a module-level dict that lives for the life of the
process, so the properties that matter are that it blocks past the limit, that
the window actually expires, and — the reason it was rewritten — that it does
not grow without bound.
"""

import pytest

from api import middleware
from config import Settings, get_settings


@pytest.fixture(autouse=True)
def _clean_limiter_state(monkeypatch: pytest.MonkeyPatch) -> None:
    middleware._request_log.clear()
    monkeypatch.setattr(middleware, "_requests_since_sweep", 0)


def _settings(**overrides: object) -> Settings:
    return Settings(
        RATE_LIMIT_ENABLED=True,
        RATE_LIMIT_MAX_REQUESTS=3,
        RATE_LIMIT_WINDOW_SECONDS=60,
        **overrides,  # type: ignore[arg-type]
    )


@pytest.fixture(autouse=True)
def _configured(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setattr(middleware, "get_settings", _settings)


def test_allows_up_to_the_limit_then_blocks() -> None:
    key = ("user", "session")
    now = 1_000.0
    assert [middleware._is_rate_limited(key, now) for _ in range(3)] == [False, False, False]
    assert middleware._is_rate_limited(key, now) is True


def test_window_expiry_frees_the_caller() -> None:
    key = ("user", "session")
    for _ in range(3):
        middleware._is_rate_limited(key, 1_000.0)
    assert middleware._is_rate_limited(key, 1_000.0) is True

    # A full window later, the old timestamps fall out and the caller is free.
    assert middleware._is_rate_limited(key, 1_000.0 + 61) is False


def test_callers_are_limited_independently() -> None:
    for _ in range(3):
        middleware._is_rate_limited(("user-a", "s"), 1_000.0)
    assert middleware._is_rate_limited(("user-a", "s"), 1_000.0) is True
    assert middleware._is_rate_limited(("user-b", "s"), 1_000.0) is False


def test_sweep_drops_buckets_that_fell_out_of_the_window() -> None:
    """Regression: state was never pruned, so a long-lived process retained an
    entry for every caller it had ever seen."""
    for i in range(50):
        middleware._is_rate_limited((f"user-{i}", "s"), 1_000.0)
    assert len(middleware._request_log) == 50

    middleware._sweep(now=1_000.0 + 61, window_seconds=60, max_buckets=10_000)

    assert len(middleware._request_log) == 0


def test_sweep_keeps_buckets_still_inside_the_window() -> None:
    middleware._is_rate_limited(("recent", "s"), 1_000.0)
    middleware._is_rate_limited(("old", "s"), 100.0)

    middleware._sweep(now=1_030.0, window_seconds=60, max_buckets=10_000)

    assert ("recent", "s") in middleware._request_log
    assert ("old", "s") not in middleware._request_log


def test_bucket_cap_evicts_least_recently_used() -> None:
    """Backstop for a burst of distinct callers inside one window."""
    for i in range(5):
        middleware._is_rate_limited((f"user-{i}", "s"), 1_000.0)

    middleware._sweep(now=1_000.0, window_seconds=60, max_buckets=2)

    assert len(middleware._request_log) == 2
    # The two most recently touched survive.
    assert ("user-3", "s") in middleware._request_log
    assert ("user-4", "s") in middleware._request_log
