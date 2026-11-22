"""Checkpointer factory: LangGraph conversation state, persisted in Postgres.

Everything here is lazy. The previous version built a ConnectionPool at import
time, which meant importing this module — or anything that transitively
imported it, which was the whole graph — required a reachable database. That
made the app impossible to import in tests without monkeypatching, and made
startup ordering depend on import order rather than on the lifespan handler.

The pool is opened explicitly from the app lifespan (see `open_checkpointer`)
and closed on shutdown, so connections are tied to the process lifecycle.
"""

from __future__ import annotations

import logging
from functools import lru_cache

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from config import get_settings

logger = logging.getLogger("onboard_agent.checkpointer")


@lru_cache(maxsize=1)
def get_pool() -> AsyncConnectionPool[AsyncConnection[DictRow]]:
    """Process-wide async connection pool, constructed but NOT opened.

    `open=False` is required: opening on construction is deprecated in
    psycopg_pool 3.2+, and an async pool must be opened from inside a running
    event loop, which import time is not.
    """
    settings = get_settings()
    return AsyncConnectionPool(
        conninfo=settings.POSTGRES_URL,
        max_size=10,
        open=False,
        # The psycopg equivalent of SQLAlchemy's pool_pre_ping: validate a
        # connection before handing it out, and replace it if it is dead.
        #
        # Without this the pool serves broken connections indefinitely after
        # any Postgres restart (maintenance, failover, OOM). Every /chat then
        # fails with AdminShutdown while /health keeps returning 200, because
        # the process is alive and the probe does not touch the database — so
        # the container is never restarted and the API stays down until
        # someone notices.
        check=AsyncConnectionPool.check_connection,
        kwargs={"autocommit": True, "row_factory": dict_row},
        connection_class=AsyncConnection[DictRow],
    )


@lru_cache(maxsize=1)
def get_checkpointer() -> AsyncPostgresSaver:
    """The single checkpointer instance.

    Must be the SAME instance for every graph invocation, or conversation
    "memory" resets between calls.
    """
    return AsyncPostgresSaver(get_pool())


async def open_checkpointer() -> None:
    """Open the pool and create the checkpointer tables. Idempotent."""
    await get_pool().open(wait=True, timeout=30.0)
    await get_checkpointer().setup()
    logger.info("checkpointer ready")


async def close_checkpointer() -> None:
    """Close the pool on shutdown so connections are released cleanly."""
    await get_pool().close()
    logger.info("checkpointer pool closed")
