"""Shared test fixtures.

Swaps the Postgres checkpointer for an in-memory one for the whole test
session, so graph-level tests run without a live Postgres. Production code is
untouched — this only changes what `graph.build_graph` resolves.

The checkpointer is now a lazily-called factory rather than a module-level
instance, so this patches the factory; nothing connects to a database just by
importing the graph any more.
"""

from collections.abc import Callable, Generator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver


@pytest.fixture(autouse=True)
def _ignore_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the suite hermetic: never read the developer's local .env.

    Settings loads PROJECT_ROOT/.env by default, so without this a checkout
    whose .env sets e.g. ENVIRONMENT=staging fails tests that assert on
    defaults — a failure that depends on a gitignored file and reproduces on
    one machine but not in CI. Tests set what they need via monkeypatch.setenv.
    """
    from config import Settings

    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.fixture(autouse=True)
def _use_memory_checkpointer(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    from config import get_settings
    from graph.build_graph import get_graph

    memory_checkpointer = MemorySaver()
    # build_graph.py does `from memory.checkpointer import get_checkpointer` at
    # import time, so patch it where it's *used*, not where it's defined.
    monkeypatch.setattr("graph.build_graph.get_checkpointer", lambda: memory_checkpointer)
    # Both are lru_cache'd; clear around every test so a graph compiled with a
    # previous test's checkpointer, or settings read before a monkeypatched
    # env var, can't leak across tests.
    get_graph.cache_clear()
    get_settings.cache_clear()
    yield
    get_graph.cache_clear()
    get_settings.cache_clear()


@pytest.fixture
def make_model() -> Callable[..., MagicMock]:
    """Factory fixture: build a stand-in for the tool-bound model."""
    return _make_model


def _make_model(*responses: AIMessage) -> MagicMock:
    """A stand-in for the tool-bound model.

    `call_llm` awaits `.ainvoke`, so the mock has to be an AsyncMock; a plain
    MagicMock returns a coroutine-less object and the node fails on await.
    Successive calls return successive responses, with the last one repeating,
    which is what a tool-calling turn needs (tool call, then final answer).
    """
    replies = list(responses)

    async def _ainvoke(_messages: Any) -> AIMessage:
        return replies.pop(0) if len(replies) > 1 else replies[0]

    model = MagicMock()
    model.ainvoke = AsyncMock(side_effect=_ainvoke)
    return model
