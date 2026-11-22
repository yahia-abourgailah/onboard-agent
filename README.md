# onboard-agent

Onboarding agent for new employees and interns at The Address Investments — a
LangGraph agent behind a FastAPI service, answering questions about company
policy, floors and departments, and mentors, in English, Arabic and
Franco-Arabic.

## Quickstart

Everything runs in Docker — the API, its two databases, and the web frontend:

```bash
cp .env.example .env        # then fill in VLLM_API_KEY and API_TOKEN
docker compose up -d --build --wait
```

Then open **<http://localhost:3100>**.

First build takes 5-10 minutes (it installs CPU-only PyTorch and bakes the
embedding model into the image) and first startup another 1-3 minutes, while it
runs migrations and ingests the PDFs in `data/` into Qdrant. After that,
restarts take seconds.

| | URL | |
|---|---|---|
| Web app | <http://localhost:3100> | what you actually use |
| API docs | <http://localhost:8000/docs> | interactive reference |
| Postgres | `localhost:5433` | 5433, not 5432 — see `docker-compose.yml` |
| Qdrant | <http://localhost:6333/dashboard> | vector store |

`docker compose down` stops everything; the volumes survive, so nothing is
re-ingested next time. `down -v` deletes them.

### Running a piece on the host

Useful when iterating. The databases stay in Docker either way.

```bash
docker compose up -d --wait postgres qdrant

source .venv/bin/activate        # prompt must read (.venv)
pip install -e ".[dev]"
python main.py                   # API on :8000

cd frontend && npm install && npm run dev   # UI on :5173, proxies to :8000
```

`.env` is written for this case — it points `POSTGRES_URL` at `localhost:5433`.
Compose overrides that with the internal service name when the API runs as a
container, so one file covers both.

## Testing

```bash
pytest                  # 102 tests, no services needed, ~6s
```

Full guide, including what to check before a deploy: [`docs/testing.md`](docs/testing.md).

## Architecture

```
browser ──► frontend (nginx :3000) ──► api (:8000) ──► input_guard ──► llm ⇄ tools
             serves the SPA and          │                  │            │
             proxies /api/, adding       │           prompt-injection     ├─ query_vector_db  Qdrant, the PDFs
             the bearer token so it      │           screen (regex)       ├─ query_sql_db     Postgres, read-only
             never reaches the browser   │                                └─ get_office_directions
                                         └─ conversation state ──► Postgres
```

The frontend is served from the same origin as the API it calls. That is what
keeps the shared `API_TOKEN` out of the browser (nginx attaches it) and lets the
httpOnly session cookies work without credentialed CORS.

- **Conversation state** is checkpointed in Postgres, keyed by a `thread_id`
  cookie, so it survives restarts.
- **`query_sql_db` runs SQL the model wrote itself**, so it is treated as a
  hostile-input boundary: single statement, SELECT/WITH only, executed in a
  `READ ONLY` transaction with a statement timeout and a row cap.
- **The graph is async** end to end; a slow completion doesn't hold a worker
  thread.

## Branching & environments

Three long-lived branches, each mapped to a deployment environment:

```
feature/*  ──►  dev  ──►  staging  ──►  main
                 │          │            │
             development  staging     production
```

- **How it works (start here):** [`docs/architecture.md`](docs/architecture.md)
- **How to test:** [`docs/testing.md`](docs/testing.md)
- **How to work:** [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **Full flow & rules:** [`docs/branching-strategy.md`](docs/branching-strategy.md)
- **Deploying to a server:** [`docs/deployment.md`](docs/deployment.md)
- **One-time GitHub config (environments, branch protection):** [`docs/github-setup.md`](docs/github-setup.md)
- **Frontend contract:** [`docs/frontend-integration.md`](docs/frontend-integration.md)
