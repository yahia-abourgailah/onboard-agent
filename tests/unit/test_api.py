"""API-layer tests: auth, validation, and the /chat response contract.

These drive the real ASGI app — routing, the auth dependency and the
middleware all run — but stub the graph, so no LLM, Postgres or Qdrant is
needed. The app is used without its lifespan for the same reason.
"""

from collections.abc import AsyncIterator, Iterator
from typing import Any
from unittest.mock import patch

import httpx
import main
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from config import get_settings

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def _api_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_TOKEN", TOKEN)
    monkeypatch.setenv("ENVIRONMENT", "development")
    get_settings.cache_clear()


@pytest.fixture
def client() -> Iterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=main.app)
    yield httpx.AsyncClient(transport=transport, base_url="http://test")


def _turn(text: str = "HR is on the first floor.") -> dict[str, Any]:
    return {"messages": [HumanMessage(content="where is HR?"), AIMessage(content=text)]}


async def test_health_is_public(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_chat_requires_a_token(client: httpx.AsyncClient) -> None:
    response = await client.post("/chat", json={"prompt": "hi"})
    assert response.status_code == 401


async def test_chat_rejects_a_wrong_token(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/chat", json={"prompt": "hi"}, headers={"Authorization": "Bearer nope"}
    )
    assert response.status_code == 401


async def test_chat_returns_the_reply_and_session_ids(client: httpx.AsyncClient) -> None:
    with patch("api.endpoints.invoke_graph", return_value=_turn()):
        response = await client.post("/chat", json={"prompt": "where is HR?"}, headers=AUTH)

    assert response.status_code == 200
    body = response.json()
    assert body["response"] == "HR is on the first floor."
    assert body["session_id"] and body["thread_id"]
    assert body["floor_map"] is None


async def test_chat_surfaces_the_floor_map_from_a_tool_call(client: httpx.AsyncClient) -> None:
    turn = {
        "messages": [
            HumanMessage(content="where is HR?"),
            ToolMessage(
                name="get_office_directions",
                tool_call_id="call-1",
                content=(
                    '{"type": "floor_map", "destination": "hr", '
                    '"url": "http://x/floor-map?highlight=hr", "route": "go left"}'
                ),
            ),
            AIMessage(content="Head left past the gates."),
        ]
    }
    with patch("api.endpoints.invoke_graph", return_value=turn):
        response = await client.post("/chat", json={"prompt": "where is HR?"}, headers=AUTH)

    assert response.json()["floor_map"]["destination"] == "hr"


async def test_chat_tolerates_list_content(client: httpx.AsyncClient) -> None:
    """Regression: multi-part content used to fail response validation with a
    500 because the field is typed as a plain string."""
    turn = {
        "messages": [
            AIMessage(content=[{"type": "text", "text": "HR is on the first floor."}]),
        ]
    }
    with patch("api.endpoints.invoke_graph", return_value=turn):
        response = await client.post("/chat", json={"prompt": "where is HR?"}, headers=AUTH)

    assert response.status_code == 200
    assert response.json()["response"] == "HR is on the first floor."


async def test_graph_failure_becomes_502_without_leaking_details(
    client: httpx.AsyncClient,
) -> None:
    with patch("api.endpoints.invoke_graph", side_effect=RuntimeError("psycopg: host=secret-db")):
        response = await client.post("/chat", json={"prompt": "hi"}, headers=AUTH)

    assert response.status_code == 502
    assert "secret-db" not in response.text


@pytest.mark.parametrize("prompt", ["", "x" * 4001])
async def test_chat_rejects_out_of_range_prompts(client: httpx.AsyncClient, prompt: str) -> None:
    """An oversized prompt is refused at the edge rather than paid for as
    LLM context."""
    response = await client.post("/chat", json={"prompt": prompt}, headers=AUTH)
    assert response.status_code == 422


async def test_stream_emits_sse_events(client: httpx.AsyncClient) -> None:
    async def fake_stream(*_args: Any, **_kwargs: Any) -> AsyncIterator[dict[str, object]]:
        yield {"type": "token", "content": "HR is "}
        yield {"type": "token", "content": "on floor 1."}
        yield {"type": "usage", "input_tokens": 10, "output_tokens": 5, "total_tokens": 15}

    with patch("api.endpoints.stream_graph_events", fake_stream):
        response = await client.post("/chat/stream", json={"prompt": "hi"}, headers=AUTH)

    assert response.status_code == 200
    body = response.text
    assert '"content": "HR is "' in body
    assert '"type": "usage"' in body
    assert '"type": "done"' in body


async def test_stream_reports_an_error_event_without_details(client: httpx.AsyncClient) -> None:
    async def failing(*_args: Any, **_kwargs: Any) -> AsyncIterator[dict[str, object]]:
        raise RuntimeError("psycopg: host=secret-db")
        yield  # pragma: no cover - makes this an async generator

    with patch("api.endpoints.stream_graph_events", failing):
        response = await client.post("/chat/stream", json={"prompt": "hi"}, headers=AUTH)

    assert '"type": "error"' in response.text
    assert "secret-db" not in response.text


async def test_floor_map_rejects_an_unknown_destination(client: httpx.AsyncClient) -> None:
    response = await client.get("/floor-map", params={"highlight": "nowhere"})
    assert response.status_code == 400


async def test_floor_map_highlights_a_known_destination(client: httpx.AsyncClient) -> None:
    response = await client.get("/floor-map", params={"highlight": "hr"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert 'class="section highlight"' in response.text


async def test_cookies_are_lax_and_not_secure_over_http(client: httpx.AsyncClient) -> None:
    """Regression: these flags used to key off ENVIRONMENT, so a production
    deploy set Secure unconditionally — and browsers silently ignore a Secure
    cookie sent over plain http://, losing conversation memory every turn with
    nothing in the logs to explain it. The internal demo runs without TLS.
    """
    with patch("api.endpoints.invoke_graph", return_value=_turn()):
        response = await client.post("/chat", json={"prompt": "hi"}, headers=AUTH)

    cookies = response.headers.get_list("set-cookie")
    assert cookies, "no session cookies were set"
    for cookie in cookies:
        assert "Secure" not in cookie
        assert "SameSite=lax" in cookie.lower() or "samesite=lax" in cookie.lower()


async def test_cookies_are_secure_and_samesite_none_over_https(
    client: httpx.AsyncClient,
) -> None:
    """Over TLS the pair flips together: SameSite=None requires Secure, and
    only then may a cross-origin frontend send them."""
    with patch("api.endpoints.invoke_graph", return_value=_turn()):
        response = await client.post("https://test/chat", json={"prompt": "hi"}, headers=AUTH)

    cookies = response.headers.get_list("set-cookie")
    assert cookies, "no session cookies were set"
    for cookie in cookies:
        assert "Secure" in cookie
        assert "samesite=none" in cookie.lower()
