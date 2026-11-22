"""LLM factory.

The base model and the tool-bound model are built lazily (lru_cache) so importing
this module never requires credentials — ChatOpenAI validates the key on
construction. Each is a single shared instance, created on first use.
"""

from functools import lru_cache

from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import BaseMessage
from langchain_core.runnables import Runnable
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from config import get_settings
from tools import tools


@lru_cache(maxsize=1)
def get_llm() -> ChatOpenAI:
    """Base chat model, pointed at an OpenAI-compatible endpoint (vLLM in prod)."""
    settings = get_settings()
    return ChatOpenAI(
        model=settings.LLM_MODEL,
        # ChatOpenAI expects a SecretStr; wrap only when a key is actually set so a
        # keyless local vLLM (which ignores auth) still works.
        api_key=SecretStr(settings.OPENAI_API_KEY) if settings.OPENAI_API_KEY else None,
        base_url=settings.OPENAI_BASE_URL or None,
        max_completion_tokens=4096,
        # Without a timeout a wedged inference server holds the request — and the
        # connection behind it — open forever; the client waits until it gives up.
        timeout=settings.LLM_TIMEOUT_SECONDS,
        max_retries=settings.LLM_MAX_RETRIES,
        # Sends stream_options={"include_usage": true}. OpenAI-compatible
        # servers omit token counts from streamed responses unless asked, so
        # without this /chat/stream reports no usage at all and every streamed
        # conversation looks free in the metrics. Verified supported by the
        # vLLM endpoint this project targets.
        stream_usage=True,
    )


@lru_cache(maxsize=1)
def get_llm_with_tools() -> Runnable[LanguageModelInput, BaseMessage]:
    """Tool-bound model so the agent node can emit tool calls."""
    return get_llm().bind_tools(tools)
