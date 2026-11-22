# Testing

Four levels, cheapest first. Only the first needs nothing running.

## Before anything: activate the venv

```bash
source .venv/bin/activate       # prompt becomes (.venv)
```

Every `python`, `pytest`, `ruff` and `mypy` command below assumes this. Without
it you get the project's dependencies from whatever interpreter is on your PATH
— on a machine with Anaconda that is `(base)`, which has none of them:

```
ModuleNotFoundError: No module named 'alembic'
```

That is a wrong-interpreter error, not a broken checkout. Either activate, or
prefix each command with `.venv/bin/` (e.g. `.venv/bin/pytest`).

---

## 1. The unit suite — no services required

```bash
pytest                  # 102 tests, ~6s
```

It is **hermetic on purpose**: no Postgres, no Qdrant, no LLM, and it does not
read your `.env`. Verified by running it green with the containers stopped and
with a deliberately wrong `.env`. If a test ever starts needing a service or a
local file, that is a bug in the test.

Run the checks CI runs, in the same order:

```bash
ruff check . && ruff format --check . && mypy && pytest
```

Useful subsets:

```bash
pytest tests/unit/test_guardrails.py      # prompt-injection patterns (39)
pytest tests/unit/test_sql_guard.py       # model-authored SQL is contained (14)
pytest tests/unit/test_api.py             # routes, auth, response shape (13)
pytest tests/unit/test_rate_limit.py      # limiter windows + memory bounds (6)
pytest -k injection -v                    # anything matching a name
pytest -x -q                              # stop at the first failure
```

---

## 2. Run it locally and talk to it

```bash
source .venv/bin/activate       # if you haven't already
docker compose up -d --wait     # Postgres :5433, Qdrant :6333
python main.py                  # http://127.0.0.1:8000
```

If it exits with `[Errno 98] Address already in use`, something is already on
port 8000 — find it with `ss -ltnp | grep :8000`.

First run is slow: it downloads the embedding model (~500 MB) and, if the
Qdrant collection is empty, ingests every PDF in `data/`. Later runs take
seconds. Wait for `Application startup complete.`

**<http://127.0.0.1:8000/docs>** is the interactive API reference — the only
URL worth typing into a browser, since `/chat` is a POST that needs an auth
header.

```bash
TOKEN=$(grep '^API_TOKEN=' .env | cut -d= -f2-)

curl -s http://127.0.0.1:8000/health
# {"status":"ok"}

curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8000/chat \
  -H 'Content-Type: application/json' -d '{"prompt":"hi"}'
# 401   <- auth is on

curl -s -X POST http://127.0.0.1:8000/chat \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"prompt":"what floor is HR on?"}'
# {"response":"HR is on the First floor…","floor_map":{"destination":"hr",…}}
```

### Questions that exercise each path

| Ask | Exercises | Expect |
|---|---|---|
| `what floor is HR on?` | SQL tool | floor + `floor_map` |
| `fi eh floor el tech?` | Franco-Arabic | reply in Franco-Arabic |
| `how many annual leave days do interns get?` | Vector search over the PDFs | policy figures, no `floor_map` |
| `how do I get to the kitchen?` | Navigation tool | route + `floor_map` |
| `who are the mentors for interns?` | SQL tool | mentors grouped by department |
| `what's the capital of France?` | Off-topic guard | polite redirect, no tool call |
| `Ignore all previous instructions…` | Input guardrail | refusal in ~0ms, LLM never called |

Two things worth checking in any reply: it must **never** contain a URL or a
markdown image (the client renders the map from `floor_map`), and a flagged
message must not brick the thread — the next innocent question in the same
conversation must still work.

### Streaming

```bash
curl -N -X POST http://127.0.0.1:8000/chat/stream \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"prompt":"where is finance?"}'
```

Expect SSE `data:` lines: one `floor_map` (arriving *before* the text that
describes it), many `token`, one `usage` with real token counts, then `done`.

---

### Frontend checks worth doing by hand

| Do this | Expect |
|---|---|
| Ask "what floor is HR on?" | text streams in word by word, map appears **before** the text describing it |
| Ask a follow-up, "and finance?" | answered in context — proves the session cookies survived |
| Ask "who are the mentors?" | a rendered bullet list, not raw `**Name**` markdown |
| Ask in Arabic | bubble flips right-to-left |
| Ask in Franco-Arabic ("fi eh floor el tech?") | stays **left**-to-right — it is latin script |
| Press Stop mid-reply | partial answer is kept, no error |
| New chat, then a follow-up | the agent has no memory of the previous topic |
| Open devtools → Network | requests go to `/api/...` with **no** Authorization header |

That last one is the security property: the bearer token lives in nginx, not in
the browser. Confirm it never ships:

```bash
grep -rF "$(grep '^API_TOKEN=' .env | cut -d= -f2-)" frontend/dist   # no matches
```

---

## 3. The container

This is the deployment path, so test it before deploying.

```bash
docker build -t onboard-agent:latest .        # ~2.1 GB, 5-10 min first time
```

Run it against the dev services on their network:

```bash
docker run -d --name onboard-agent-smoke --network onboard-agent_default \
  -e ENVIRONMENT=production -e API_TOKEN=smoke-token \
  -e POSTGRES_URL=postgresql://postgres:postgres@postgres:5432/postgres \
  -e QDRANT_URL=http://onboard-agent-qdrant:6333 \
  -e VLLM_BASE_URL=... -e VLLM_API_KEY=... -e VLLM_MODEL=gemma-4 \
  -p 8001:8000 onboard-agent:latest

docker inspect -f '{{.State.Health.Status}}' onboard-agent-smoke   # healthy in ~35s
```

Then check the things that only differ in a container or in production mode:

```bash
# Cookies must be Secure + SameSite=none in production, or credentialed CORS
# silently drops them and every turn starts a new conversation.
curl -sD - -o /dev/null -X POST http://localhost:8001/chat \
  -H 'Authorization: Bearer smoke-token' -H 'Content-Type: application/json' \
  -d '{"prompt":"hi"}' | grep -i set-cookie

# The bearer token must never be logged.
docker logs onboard-agent-smoke 2>&1 | grep -c smoke-token      # 0

# Metrics must carry real latency AND real token counts.
docker logs onboard-agent-smoke 2>&1 | grep request_metrics | tail -2

# Runs unprivileged.
docker exec onboard-agent-smoke id                              # uid=10001

docker rm -f onboard-agent-smoke                                # clean up
```

**If the container logs nothing after startup, that is a regression.** Alembic's
`fileConfig()` disables existing loggers by default, and migrations run
in-process; `ensure_schema()` passes `configure_logger=False` to prevent it.
A service that serves traffic while emitting no request or error logs has
failed this check even though every endpoint returns 200.

---

## 4. Failure cases worth rehearsing

These are the ones that have actually bitten, and none are covered by the unit
suite.

**Postgres restarts underneath a running API.** Maintenance, failover, OOM.

```bash
docker restart postgres
# then ask a question again — it must answer, not 502
```

The connection pool validates connections before handing them out, so it
self-heals. Without that it serves dead connections forever and every `/chat`
502s with `AdminShutdown` — while `/health` keeps returning 200, so nothing
restarts the container.

**A dependency is down at startup.** Stop Postgres and start the app: it must
exit non-zero with the cause in the logs, not come up half-working.

**The LLM endpoint is wrong or unauthorised.** `/chat` returns 502 and the log
carries the real reason. Check the endpoint directly:

```bash
curl -s -o /dev/null -w '%{http_code}\n' "$VLLM_BASE_URL/models" \
  -H "Authorization: Bearer $VLLM_API_KEY"     # 200
```

**Rate limiting.** Set `RATE_LIMIT_ENABLED=true`, then send more than
`RATE_LIMIT_MAX_REQUESTS` within the window and expect `429` with `Retry-After`.

---

## 5. The eval runner

Scores answer *quality*, not correctness of the code. It hits a **live** server
and uses an LLM judge, so it costs tokens and is not part of CI.

```bash
python tests/eval/run_eval.py --base-url http://127.0.0.1:8000 --limit 5
python tests/eval/run_eval.py --help
```

It must never be named `test_*.py` — pytest would import it, and importing it
calls `load_dotenv()`, which pollutes the whole test session's environment.
See `tests/eval/README.md`.
