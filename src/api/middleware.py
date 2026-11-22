"""Cross-cutting HTTP concerns: CORS, request logging, and rate limiting."""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.security import get_user_id
from config import get_settings

logger = logging.getLogger("onboard_agent")
logging.basicConfig(level=logging.INFO)

# Rate-limit state, keyed by (hashed token, session) -> recent request times.
#
# This is per process, which is why the container runs a single uvicorn worker:
# N workers would allow N times the configured limit. It is an OrderedDict so
# eviction can drop the least-recently-touched bucket — the previous plain dict
# was never pruned, so a long-lived process retained an entry for every caller
# it had ever seen and grew without bound.
_request_log: OrderedDict[tuple[str, str], list[float]] = OrderedDict()

# Full sweeps are O(buckets); amortise them instead of running one per request.
_SWEEP_EVERY = 256
_requests_since_sweep = 0


def _sweep(now: float, window_seconds: int, max_buckets: int) -> None:
    """Drop buckets with no requests left in the window, then enforce the cap."""
    cutoff = now - window_seconds
    stale = [key for key, times in _request_log.items() if not times or times[-1] < cutoff]
    for key in stale:
        del _request_log[key]

    # Backstop for a burst of distinct callers inside a single window: evict
    # least-recently-touched first. Evicting an active bucket only resets that
    # caller's window, which is the safe direction to fail for a demo service.
    while len(_request_log) > max_buckets:
        _request_log.popitem(last=False)


def _is_rate_limited(key: tuple[str, str], now: float) -> bool:
    """Record this request and report whether it exceeds the configured limit."""
    global _requests_since_sweep

    settings = get_settings()
    window_seconds = settings.RATE_LIMIT_WINDOW_SECONDS
    cutoff = now - window_seconds

    _requests_since_sweep += 1
    if _requests_since_sweep >= _SWEEP_EVERY:
        _requests_since_sweep = 0
        _sweep(now, window_seconds, settings.RATE_LIMIT_MAX_BUCKETS)

    history = _request_log.get(key)
    if history is None:
        history = []
        _request_log[key] = history
    else:
        _request_log.move_to_end(key)

    history[:] = [timestamp for timestamp in history if timestamp >= cutoff]

    if len(history) >= settings.RATE_LIMIT_MAX_REQUESTS:
        return True

    history.append(now)
    return False


def setup_middleware(app: FastAPI) -> None:
    settings = get_settings()

    app.add_middleware(
        CORSMiddleware,
        # Origins come from config, per environment — never a credentialed wildcard.
        allow_origins=settings.cors_allow_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def log_requests(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        start = time.perf_counter()
        # Re-read per request: get_settings() is cached, so this is a dict
        # lookup rather than the .env file parse it used to be.
        settings = get_settings()

        auth_header = request.headers.get("Authorization")
        token = None
        if auth_header is not None:
            scheme, _, raw_token = auth_header.partition(" ")
            if scheme.lower() == "bearer":
                token = raw_token
        # Hashed at the boundary — `user_id` is safe to log and to keep as a
        # rate-limit bucket key; the raw token never leaves this scope.
        user_id = get_user_id(token)
        session_id = request.cookies.get("session_id") or "anonymous"

        if settings.RATE_LIMIT_ENABLED and _is_rate_limited((user_id, session_id), time.time()):
            logger.warning("rate_limit_exceeded user=%s session=%s", user_id, session_id)
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Rate limit exceeded"},
                headers={"Retry-After": str(settings.RATE_LIMIT_WINDOW_SECONDS)},
            )

        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000
        logger.info(
            "%s %s -> %s (%.1fms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )

        if settings.METRICS_ENABLED:
            logger.info(
                "request_metrics user=%s session=%s latency_ms=%.2f",
                user_id,
                session_id,
                duration_ms,
            )

        return response
