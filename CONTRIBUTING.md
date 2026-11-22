# Contributing

## Branching

We use an environment-branch model — see
[`docs/branching-strategy.md`](docs/branching-strategy.md) for the full flow.

TL;DR: branch off `dev`, PR back into `dev`, promote `dev → staging → main`.

## Local setup

```bash
docker compose up -d --wait          # Postgres :5433, Qdrant :6333
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

`pytest` itself needs neither service — the suite stubs the checkpointer, the
model and the vector store — but running the app does.

## Before opening a PR

Run the same checks CI runs:

```bash
ruff check . && ruff format --check .
mypy
pytest
```

Activate the venv first (`source .venv/bin/activate`) — on a machine with
Anaconda, an unactivated shell runs `(base)` and every command fails with
`ModuleNotFoundError`.

`pytest` needs no services and does not read your `.env`. For running the
app, the container, and the failure cases worth rehearsing before a deploy,
see [`docs/testing.md`](docs/testing.md).

## Commit / PR conventions

- One logical change per PR; keep them small and reviewable.
- Never commit secrets or environment-specific values (see `.env.example`).
- Don't change behavior and structure in the same commit.
