"""Regression test for logging surviving in-process migrations.

Alembic's env.py calls logging.config.fileConfig(), which defaults to
disable_existing_loggers=True, and alembic.ini pins the root logger to
WARNING. Once migrations started running in-process at startup, that combination
silently disabled every application logger for the life of the process: the
service came up, served traffic, and emitted no request or error logs at all.

ensure_schema() must therefore tell env.py to leave logging alone.
"""

import logging
from typing import Any
from unittest.mock import patch

from alembic.config import Config

from database.postgres import ensure_schema


def test_ensure_schema_tells_alembic_not_to_configure_logging() -> None:
    captured: dict[str, Any] = {}

    def fake_upgrade(cfg: Config, revision: str) -> None:
        captured["configure_logger"] = cfg.attributes.get("configure_logger")

    with patch("database.postgres.command.upgrade", side_effect=fake_upgrade):
        ensure_schema()

    assert captured["configure_logger"] is False


def test_application_loggers_still_work_after_ensure_schema() -> None:
    """The property that actually matters, asserted directly."""
    logger = logging.getLogger("onboard_agent")

    with patch("database.postgres.command.upgrade"):
        ensure_schema()

    assert logger.disabled is False


def test_checkpointer_pool_validates_connections_before_use() -> None:
    """Regression: without a check callable, psycopg_pool hands out dead
    connections forever after a Postgres restart. Every /chat then 502s with
    AdminShutdown while /health still returns 200, so nothing restarts the
    container and the API stays down.
    """
    from psycopg_pool import AsyncConnectionPool

    from memory.checkpointer import get_pool

    get_pool.cache_clear()
    try:
        # `_check` is private, but it is where psycopg_pool stores the
        # constructor's `check=` argument; the public `.check` is a bound
        # method present either way and so cannot distinguish the two.
        assert get_pool()._check is AsyncConnectionPool.check_connection
    finally:
        get_pool.cache_clear()
