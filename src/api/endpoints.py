"""HTTP routes for the onboarding agent: a public health check plus a
token-protected /chat that runs the agent graph.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import Response as FastAPIResponse
from fastapi.responses import StreamingResponse
from langchain_core.messages import BaseMessage, ToolMessage
from pydantic import BaseModel, Field

from api.metrics import log_request_metrics
from api.security import verify_token
from config import FLOOR_SVG_PATH, MAPS_JSON_PATH
from graph.build_graph import invoke_graph, stream_graph_events
from tools.navigation_tool import NAVIGATION_TOOL_NAME, parse_floor_map

router = APIRouter()
logger = logging.getLogger("onboard_agent")

with open(FLOOR_SVG_PATH, encoding="utf-8") as f:
    _FLOOR_SVG = f.read()

with open(MAPS_JSON_PATH, encoding="utf-8") as f:
    _VALID_DESTINATIONS = list(json.load(f).keys())

# Bounds the request body so an oversized prompt is rejected at the edge rather
# than being paid for as LLM context.
MAX_PROMPT_CHARS = 4000


class ChatRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)


class ChatResponse(BaseModel):
    response: str
    session_id: str
    thread_id: str
    floor_map: dict[str, object] | None = None
    # {"destination", "url", "route"} when directions were given


def _set_session_cookies(
    response: Response, http_request: Request, session_id: str, thread_id: str
) -> None:
    """Attach the session/thread cookies with flags matching the connection.

    Driven by the request scheme, NOT by the environment. Keying this off
    `ENVIRONMENT == production` set Secure unconditionally, and a browser
    silently ignores a Secure cookie sent over plain http:// — so a production
    deploy without TLS (which docs/deployment.md describes as the norm for the
    internal demo) lost conversation memory on every turn, with no error
    anywhere to explain it.

    SameSite=None additionally *requires* Secure, so the two move together:
      http  -> Lax, no Secure. Correct for the standard setup, where the
               frontend proxies /api/ from its own origin (same-site).
      https -> None + Secure, which also permits a cross-origin frontend.

    uvicorn runs with --proxy-headers, so the scheme reflects
    X-Forwarded-Proto when TLS terminates at a reverse proxy.
    """
    https = http_request.url.scheme == "https"
    for name, value in (("session_id", session_id), ("thread_id", thread_id)):
        response.set_cookie(
            name,
            value,
            httponly=True,
            secure=https,
            samesite="none" if https else "lax",
        )


def _message_text(message: BaseMessage | None) -> str:
    """Coerce a message's content to plain text.

    `.content` is typed as str | list[...] — the list form shows up with
    multi-part/multimodal responses. Returning it straight from a `str`-typed
    response field raised a validation error and produced a 500.
    """
    if message is None:
        return ""
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            part if isinstance(part, str) else str(part.get("text", ""))
            for part in content
            if isinstance(part, str | dict)
        ]
        return "".join(parts)
    return str(content)


def _extract_floor_map(messages: Sequence[BaseMessage]) -> dict[str, object] | None:
    """Pull the most recent get_office_directions tool result out of this
    turn's messages, if the agent called it, so the frontend can render the
    highlighted floor map instead of relying on the LLM to describe it."""
    for msg in reversed(messages):
        if isinstance(msg, ToolMessage) and msg.name == NAVIGATION_TOOL_NAME:
            if not isinstance(msg.content, str):
                return None
            return parse_floor_map(msg.content)
    return None


def _total_usage(messages: Sequence[BaseMessage]) -> dict[str, Any] | None:
    """Sum token usage across every model message produced this turn.

    A tool-calling turn runs the model more than once, so reporting only the
    final message would undercount the cost of exactly the requests that cost
    the most.
    """
    totals: dict[str, Any] = {}
    for msg in messages:
        usage = getattr(msg, "usage_metadata", None)
        if not usage:
            continue
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            value = usage.get(key)
            if isinstance(value, int):
                totals[key] = totals.get(key, 0) + value
    return totals or None


def _sse(payload: dict[str, object]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@router.get("/health")
def health() -> dict[str, str]:
    """Public liveness probe — intentionally unauthenticated for load balancers."""

    return {"status": "ok"}


@router.get("/floor-map")
def floor_map(highlight: str | None = None) -> FastAPIResponse:
    """Public by design: an <img src="..."> tag in the chat UI can't attach
    a bearer token, and the SVG itself has no sensitive content."""
    svg = _FLOOR_SVG
    if highlight is not None:
        if highlight not in _VALID_DESTINATIONS:
            raise HTTPException(
                400, f"Unknown destination '{highlight}'. Valid: {_VALID_DESTINATIONS}"
            )
        svg = svg.replace(
            f'<g id="{highlight}" class="section">',
            f'<g id="{highlight}" class="section highlight">',
        )
    return FastAPIResponse(
        content=svg,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.post("/chat", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    http_request: Request,
    response: Response,
    _token: str = Depends(verify_token),
) -> ChatResponse:
    session_id = http_request.cookies.get("session_id") or str(uuid.uuid4())
    thread_id = http_request.cookies.get("thread_id") or str(uuid.uuid4())

    _set_session_cookies(response, http_request, session_id, thread_id)

    started = time.perf_counter()
    try:
        result = await invoke_graph(request.prompt, thread_id)
    except Exception as exc:
        logger.exception("Chat request failed. thread_id=%s", thread_id)
        raise HTTPException(status_code=502, detail="Chatbot request failed.") from exc

    messages = result["messages"]
    # Real values: latency and usage were previously hardcoded to 0.0/None, so
    # every metrics line recorded a free, instantaneous request.
    log_request_metrics(
        user_id=session_id,
        session_id=session_id,
        latency_ms=(time.perf_counter() - started) * 1000,
        usage_metadata=_total_usage(messages),
    )

    return ChatResponse(
        response=_message_text(messages[-1] if messages else None),
        session_id=session_id,
        thread_id=thread_id,
        floor_map=_extract_floor_map(messages),
    )


@router.post("/chat/stream")
async def chat_stream(
    request: ChatRequest,
    http_request: Request,
    _token: str = Depends(verify_token),
) -> StreamingResponse:
    session_id = http_request.cookies.get("session_id") or str(uuid.uuid4())
    thread_id = http_request.cookies.get("thread_id") or str(uuid.uuid4())

    async def events() -> AsyncIterator[str]:
        started = time.perf_counter()
        usage: dict[str, Any] | None = None
        try:
            async for event in stream_graph_events(request.prompt, thread_id):
                if event.get("type") == "usage":
                    # Recorded for metrics and forwarded, so a client can show
                    # cost the same way it would from /chat.
                    usage = {k: v for k, v in event.items() if k != "type"}
                yield _sse(event)
        except Exception:
            logger.exception("Streaming chat request failed. thread_id=%s", thread_id)
            yield _sse({"type": "error", "detail": "Chatbot request failed."})
            return
        finally:
            log_request_metrics(
                user_id=session_id,
                session_id=session_id,
                latency_ms=(time.perf_counter() - started) * 1000,
                usage_metadata=usage,
            )

        yield _sse({"type": "done", "session_id": session_id, "thread_id": thread_id})

    stream = StreamingResponse(
        events(),
        media_type="text/event-stream",
        # Proxies buffer text/event-stream by default, which defeats streaming:
        # the client gets the whole reply at once when the response completes.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
    _set_session_cookies(stream, http_request, session_id, thread_id)
    return stream


@router.post("/new-chat")
def new_chat(response: Response, _token: str = Depends(verify_token)) -> dict[str, str]:
    response.delete_cookie("session_id")
    response.delete_cookie("thread_id")
    return {"status": "new chat ready"}
