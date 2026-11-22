"""Alembic environment.

The database URL comes from application config (POSTGRES_URL), not from
alembic.ini. This file used to hardcode a local SQLite path, which meant the
CLI and the running application migrated two different databases.

`sqlalchemy.url` set programmatically on the Config still wins, so
database.postgres.ensure_schema() can inject the URL it is already using.
"""

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlmodel import SQLModel

# migrations/env.py -> project root -> src, so `config` and `database.schema`
# import the same way they do when the app runs.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

# Importing the models is what registers the tables on SQLModel.metadata.
# Without it target_metadata is empty and `alembic revision --autogenerate`
# emits a migration that drops every table.
import database.schema  # noqa: E402,F401
from config import get_settings  # noqa: E402

config = context.config

# alembic.ini ships an inert placeholder URL; anything that isn't a real URL
# set by the caller is replaced with the configured application database.
_configured_url = config.get_main_option("sqlalchemy.url", None)
if not _configured_url or _configured_url.startswith("driver://"):
    config.set_main_option("sqlalchemy.url", get_settings().sqlalchemy_url)

# Alembic's documented hook for embedded use. When the app runs migrations
# in-process at startup (database.postgres.ensure_schema), it has already
# configured logging, and fileConfig() here would tear that down: it defaults
# to disable_existing_loggers=True, and alembic.ini pins the root logger to
# WARNING. The symptom is brutal to diagnose — the service starts, serves
# traffic, and silently emits no request or error logs for the rest of its
# life. disable_existing_loggers=False additionally protects the CLI path.
if config.attributes.get("configure_logger", True) and config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = SQLModel.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (emit SQL, no DBAPI needed)."""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode against a live connection."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
