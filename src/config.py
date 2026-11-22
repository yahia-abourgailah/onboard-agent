"""Environment-aware application configuration.

Config is loaded from environment variables (12-factor). Each deployment
environment — development, staging, production — supplies its own values via
the platform's secret/variable store; nothing is hardcoded here.

`get_settings()` is the only supported entry point and is cached: building a
Settings object re-reads and re-parses the .env file from disk, which is far
too expensive to do per request (it previously ran on every authenticated
call, from both the auth dependency and the logging middleware).
"""

import os
from collections.abc import MutableMapping
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# config.py already sits at src/config.py, so go up one level to reach project root
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
MAPS_JSON_PATH = DATA_DIR / "maps.json"
FLOOR_SVG_PATH = DATA_DIR / "floor.svg"

# Absolute, so the file is found no matter what the working directory is. The
# container deliberately runs from a writable dir outside the code tree, where
# a relative ".env" would silently resolve to nothing.
ENV_FILE = PROJECT_ROOT / ".env"


class Environment(StrEnum):
    """Deployment environment, one per long-lived branch."""

    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class Settings(BaseSettings):
    """Application settings, validated at process startup."""

    model_config = SettingsConfigDict(
        # env_prefix is intentionally left off: OPENAI_API_KEY is a well-known name
        # the OpenAI/LangChain client also reads, so we keep it un-prefixed rather
        # than forcing ONBOARD_OPENAI_API_KEY. Env var names below map 1:1.
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        # Field names still work as keyword arguments even where a
        # validation_alias is declared below (tests construct Settings directly).
        populate_by_name=True,
    )

    environment: Environment = Field(default=Environment.DEVELOPMENT)
    debug: bool = Field(default=False)

    # --- LLM -----------------------------------------------------------------
    # The inference server is vLLM behind an OpenAI-compatible API, and it gets
    # referred to by both vocabularies: OPENAI_* is what the OpenAI/LangChain
    # client itself reads, VLLM_* is what the deployment config calls it. Both
    # names are accepted for each field; OPENAI_* wins if both are set.
    OPENAI_API_KEY: str = Field(
        default="",
        validation_alias=AliasChoices("OPENAI_API_KEY", "VLLM_API_KEY"),
    )
    OPENAI_BASE_URL: str = Field(
        default="",
        validation_alias=AliasChoices("OPENAI_BASE_URL", "VLLM_BASE_URL"),
    )
    LLM_MODEL: str = Field(
        default="gemma-4",
        validation_alias=AliasChoices("LLM_MODEL", "VLLM_MODEL"),
        description="Model name passed to the OpenAI-compatible endpoint.",
    )
    LLM_TIMEOUT_SECONDS: float = Field(
        default=60.0,
        gt=0,
        description=(
            "Per-request timeout for the chat model. Without this a hung or "
            "wedged inference server holds the HTTP request open indefinitely."
        ),
    )
    LLM_MAX_RETRIES: int = Field(
        default=2,
        ge=0,
        description="Retries the LLM client makes on transient/connection errors.",
    )

    # --- Data stores ---------------------------------------------------------
    QDRANT_URL: str = Field(
        default="http://localhost:6333",
        description="URL of the Qdrant vector store used for the knowledge base.",
    )
    VECTOR_COLLECTION_NAME: str = Field(default="onboarding_kb")
    EMBEDDING_MODEL: str = Field(
        default="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        description="Must match the model baked into the image by the Dockerfile.",
    )
    POSTGRES_URL: str = Field(
        default="postgresql://postgres:postgres@localhost:5432/postgres",
        description=(
            "The single application database. Backs both the reference tables "
            "(departments, floors, mentors) and the LangGraph checkpointer."
        ),
    )
    SQL_MAX_ROWS: int = Field(
        default=200,
        gt=0,
        description=(
            "Hard cap on rows returned to the LLM by the SQL tool. The model "
            "writes its own SQL, so an unbounded join must not be able to pull "
            "an entire table into the prompt."
        ),
    )
    SQL_STATEMENT_TIMEOUT_MS: int = Field(
        default=5_000,
        gt=0,
        description="Server-side statement timeout for model-authored SQL.",
    )

    # --- API -----------------------------------------------------------------
    API_TOKEN: str = Field(
        default="",
        description="Secret token clients must send in the Authorization header.",
    )
    ALLOW_UNAUTHENTICATED: bool = Field(
        default=False,
        description=(
            "Allow unauthenticated requests when API_TOKEN is unset. Local development "
            "only, and only takes effect in the development environment. Defaults to "
            "False so a deployment that forgets to configure API_TOKEN fails closed."
        ),
    )
    PUBLIC_API_BASE_URL: str = Field(
        default="http://localhost:8000",
        description=(
            "Base URL embedded in floor-map links. Must be the address the "
            "BROWSER can reach, not the container's own."
        ),
    )
    # Explicit CORS allow-list, empty by default (no cross-origin). Set per
    # environment, e.g. CORS_ALLOW_ORIGINS='["https://app.example.com"]'.
    cors_allow_origins: list[str] = Field(default_factory=list)

    RATE_LIMIT_ENABLED: bool = Field(default=False)
    RATE_LIMIT_MAX_REQUESTS: int = Field(default=20, gt=0)
    RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, gt=0)
    RATE_LIMIT_MAX_BUCKETS: int = Field(
        default=10_000,
        gt=0,
        description=(
            "Ceiling on tracked rate-limit buckets. State is per process and "
            "keyed by caller, so without a ceiling a long-lived process leaks "
            "memory for every distinct caller it has ever seen."
        ),
    )

    METRICS_ENABLED: bool = Field(default=True)
    INPUT_GUARDRAIL_ENABLED: bool = Field(default=True)

    # --- Tracing -------------------------------------------------------------
    # Applied to the process environment by apply_tracing_env(); LangSmith is
    # configured through env vars read by langchain_core at trace time.
    LANGSMITH_TRACING: bool = Field(default=False)
    LANGSMITH_API_KEY: str = Field(default="")
    LANGSMITH_PROJECT: str = Field(default="")
    LANGSMITH_ENDPOINT: str = Field(default="")

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def sqlalchemy_url(self) -> str:
        """POSTGRES_URL rewritten for SQLAlchemy.

        Two consumers need the same database through different drivers:
        psycopg_pool (the checkpointer) takes a plain libpq conninfo string,
        while SQLAlchemy picks its DBAPI from the URL scheme and defaults
        "postgresql://" to psycopg2 — which this project does not install. The
        canonical value stays libpq-shaped; the driver is added only here.
        """
        url = self.POSTGRES_URL
        scheme, separator, rest = url.partition("://")
        if not separator:
            return url
        # Already driver-qualified (postgresql+psycopg://, +asyncpg, ...).
        if "+" in scheme:
            return url
        if scheme in ("postgres", "postgresql"):
            return f"postgresql+psycopg://{rest}"
        return url

    @model_validator(mode="after")
    def _check_production_invariants(self) -> "Settings":
        """Fail fast on config that is unsafe specifically in production.

        These are startup errors on purpose: a production deploy that is
        missing its token, or that would accept anonymous traffic, should stop
        the rollout rather than come up quietly in a weaker mode.
        """
        if self.environment is not Environment.PRODUCTION:
            return self
        if not self.API_TOKEN:
            raise ValueError("API_TOKEN must be set in production")
        if self.ALLOW_UNAUTHENTICATED:
            raise ValueError("ALLOW_UNAUTHENTICATED must be False in production")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return validated settings; fail fast on invalid environment config.

    Cached for the life of the process. Tests that manipulate the environment
    should call `get_settings.cache_clear()`.
    """
    return Settings()


def apply_tracing_env(
    settings: Settings | None = None,
    env: MutableMapping[str, str] | None = None,
) -> None:
    """Publish LangSmith settings into the process environment.

    langchain_core reads tracing configuration from environment variables at
    trace time, so declaring LANGSMITH_* in Settings alone did nothing — the
    four fields existed in config and were referenced nowhere. Called once from
    the app lifespan. Only non-empty values are exported, so this never
    overwrites a variable the platform already set.

    `env` defaults to the real process environment; tests pass a plain dict so
    they can assert on the result without enabling tracing for the whole
    session (langchain caches its tracing client, so a leak there makes the
    rest of the suite issue real API calls).
    """
    settings = settings or get_settings()
    target = os.environ if env is None else env

    if not settings.LANGSMITH_TRACING:
        # Explicitly off rather than absent, so a stale inherited value in the
        # container environment cannot silently re-enable tracing.
        target["LANGSMITH_TRACING"] = "false"
        return

    target["LANGSMITH_TRACING"] = "true"
    for name, value in (
        ("LANGSMITH_API_KEY", settings.LANGSMITH_API_KEY),
        ("LANGSMITH_PROJECT", settings.LANGSMITH_PROJECT),
        ("LANGSMITH_ENDPOINT", settings.LANGSMITH_ENDPOINT),
    ):
        if value:
            target[name] = value
