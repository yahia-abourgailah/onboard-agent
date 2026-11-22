"""Database connection, schema management, and the read-only query helper.

Backed by Postgres — the same instance the LangGraph checkpointer uses, so the
service has exactly one stateful dependency rather than a Postgres for
conversation state plus a container-local SQLite file for reference data.

Schema and seed data are owned solely by Alembic (see migrations/).
`ensure_schema()` runs `alembic upgrade head` at startup, which replaced the
old create_all()-and-seed path: that path meant a fresh container came up with
tables Alembic had never stamped, so migrations silently never ran.

The engine is built lazily so importing this module never opens a connection.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from functools import lru_cache

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlmodel import Session, create_engine

from config import PROJECT_ROOT, get_settings

logger = logging.getLogger("onboard_agent.database")

ALEMBIC_INI_PATH = PROJECT_ROOT / "alembic.ini"

# The model writes this SQL itself, so the tool is treated as a hostile-input
# boundary. Three independent layers guard it:
#   1. this prefix check (only SELECT / WITH may start a statement),
#   2. a single-statement check — unlike sqlite3, psycopg happily executes
#      "select 1; drop table x" as one call, so this one is load-bearing,
#   3. a READ ONLY transaction with a statement timeout, which is what
#      actually enforces the guarantee at the server.
_ALLOWED_PREFIXES = ("select", "with")
_TRAILING_SEMICOLONS = re.compile(r";\s*$")


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Process-wide SQLAlchemy engine, created on first use."""
    settings = get_settings()
    return create_engine(
        # +psycopg: this project installs psycopg 3, not the psycopg2 that
        # SQLAlchemy would otherwise infer from a bare postgresql:// URL.
        settings.sqlalchemy_url,
        echo=False,
        pool_pre_ping=True,  # drop connections killed by a DB restart or idle reaper
        pool_size=5,
        max_overflow=5,
    )


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


def ensure_schema() -> None:
    """Bring the database up to the latest migration. Idempotent.

    Alembic is the single source of truth for both the table definitions and
    the seeded reference rows, so this is the only path that creates schema.
    """
    alembic_cfg = Config(str(ALEMBIC_INI_PATH))
    # We own logging in-process; tell env.py not to run fileConfig(). See the
    # comment there — without this the app goes silent after startup.
    alembic_cfg.attributes["configure_logger"] = False
    alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", get_settings().sqlalchemy_url)
    command.upgrade(alembic_cfg, "head")
    logger.info("database schema is at head")


def _reject(sql_query: str) -> str | None:
    """Return an error message if this statement must not run, else None."""
    normalized = sql_query.strip().lower()
    if not normalized:
        return "Error: an empty query was provided. No query was run."
    if not normalized.startswith(_ALLOWED_PREFIXES):
        return "Error: only SELECT statements are allowed. No query was run."
    # Strip the one legal trailing semicolon, then reject any that remain:
    # anything left means a second statement was smuggled in.
    if ";" in _TRAILING_SEMICOLONS.sub("", normalized):
        return "Error: only a single statement may be run. No query was run."
    return None


def run_query(sql_query: str) -> str:
    """Execute a read-only SELECT and return the results as plain text.

    Raises no exceptions to the caller — failures come back as strings so the
    calling tool can hand them to the LLM. The message is deliberately generic:
    driver exceptions carry table names, column lists and connection details
    that should not reach the model's context or the user's screen.
    """
    rejection = _reject(sql_query)
    if rejection is not None:
        return rejection

    settings = get_settings()

    try:
        with get_engine().connect() as conn:
            # READ ONLY must be the first statement in the transaction, so it
            # goes before the timeout. Together these bound what model-authored
            # SQL can do (no writes) and how long it can run.
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text(f"SET LOCAL statement_timeout = {settings.SQL_STATEMENT_TIMEOUT_MS}"))
            result = conn.execute(text(sql_query))
            columns = list(result.keys())
            # fetchmany, not fetchall: the model can write an unbounded join and
            # the whole result would otherwise be pulled into memory and prompt.
            rows = result.fetchmany(settings.SQL_MAX_ROWS)
            truncated = result.fetchone() is not None
    except Exception:
        # Logged in full for operators; summarised for the model.
        logger.exception("model-authored SQL failed")
        return "Error: that query could not be run. Try rephrasing the question."

    if not rows:
        return "No matching records found."

    lines = [", ".join(columns)]
    lines.extend(", ".join(str(value) for value in row) for row in rows)
    if truncated:
        lines.append(f"... (truncated to the first {settings.SQL_MAX_ROWS} rows)")
    return "\n".join(lines)
