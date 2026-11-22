"""Tests for how the chat model is configured.

These assert on construction only — no request is made.
"""

from collections.abc import Iterator

import pytest

from config import get_settings
from model.llm import get_llm


@pytest.fixture
def _llm_credentials(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The OpenAI client refuses to construct without a key, and the suite
    deliberately does not read the developer's .env."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://vllm.invalid/v1")
    get_settings.cache_clear()
    get_llm.cache_clear()
    yield
    get_llm.cache_clear()


def test_requests_usage_on_streamed_responses(_llm_credentials: None) -> None:
    """Regression: OpenAI-compatible servers omit token counts from streamed
    responses unless stream_options.include_usage is set. Without it
    /chat/stream reported no usage at all and every streamed conversation
    looked free in the metrics.
    """
    assert get_llm().stream_usage is True


def test_has_a_request_timeout_and_retries(_llm_credentials: None) -> None:
    """A wedged inference server must not hold a request open indefinitely."""
    llm = get_llm()
    assert llm.request_timeout == get_settings().LLM_TIMEOUT_SECONDS
    assert llm.max_retries == get_settings().LLM_MAX_RETRIES


def test_model_name_comes_from_config(_llm_credentials: None) -> None:
    monkeypatch_free = get_settings().LLM_MODEL
    assert get_llm().model_name == monkeypatch_free
