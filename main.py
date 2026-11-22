"""Application entrypoint: the FastAPI ASGI app.

Startup brings dependencies up in order and fails loudly if any of them is
unreachable, so a container that cannot serve traffic exits instead of
accepting requests and erroring on each one.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib import import_module
from pathlib import Path

import uvicorn
from fastapi import FastAPI

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_ROOT = PROJECT_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

router = import_module("api.endpoints").router
setup_middleware = import_module("api.middleware").setup_middleware
_config = import_module("config")
get_settings = _config.get_settings
apply_tracing_env = _config.apply_tracing_env
_database = import_module("database.postgres")
ensure_schema = _database.ensure_schema
_checkpointer = import_module("memory.checkpointer")
open_checkpointer = _checkpointer.open_checkpointer
close_checkpointer = _checkpointer.close_checkpointer
get_vector_store = import_module("vectorstore.creation").get_vector_store
get_graph = import_module("graph.build_graph").get_graph

logger = logging.getLogger("onboard_agent")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logger.info("starting onboard-agent env=%s", settings.environment)

    # Tracing first, so anything the rest of startup does is captured.
    apply_tracing_env(settings)

    # Schema before the checkpointer: both live in the same database, and
    # migrations should be the first thing to touch it.
    ensure_schema()
    await open_checkpointer()

    # Warm the expensive singletons so the first user request doesn't pay for
    # embedding-model load and graph compilation.
    get_vector_store()
    get_graph()

    logger.info("startup complete")
    try:
        yield
    finally:
        await close_checkpointer()


app = FastAPI(title="onboard-agent", lifespan=lifespan)
setup_middleware(app)
app.include_router(router)


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
