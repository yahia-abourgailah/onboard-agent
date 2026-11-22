# How this app works

A guide to the moving parts, written for someone about to change something.

For running it, see the [README](../README.md). For testing, [`testing.md`](testing.md).

---

## 1. What it is

A chatbot for new joiners at The Address Investments. They ask things like
"what floor is HR on?" or "how many leave days do I get?", in English, Arabic,
or Franco-Arabic, and it answers **only** from company data — never from what
the language model happens to know.

---

## 2. The four containers

`docker compose up -d --build --wait` starts all four.

| Container | What it does | Port |
|---|---|---|
| **frontend** | Serves the web app. Also forwards `/api/*` to the API. | 3100 |
| **api** | The agent. FastAPI + LangGraph. | 8000 |
| **postgres** | Conversation history **and** the department/mentor tables. | 5433 |
| **qdrant** | The searchable copy of the PDFs in `data/`. | 6333 |

```
             ┌────────────────────────────────────────────┐
  browser ──►│ frontend  (nginx)                          │
  :3100      │   • serves the React app                   │
             │   • forwards /api/* to the API             │
             │   • adds the secret token here             │
             └───────────────────┬────────────────────────┘
                                 │
                                 ▼
             ┌────────────────────────────────────────────┐
             │ api  (FastAPI + LangGraph)                 │
             └──────┬──────────────────────┬──────────────┘
                    │                      │
                    ▼                      ▼
             ┌─────────────┐        ┌─────────────┐        ┌──────────────┐
             │  postgres   │        │   qdrant    │        │  vLLM server │
             │  history +  │        │  the PDFs   │        │  (external,  │
             │  the tables │        │             │        │   gemma-4)   │
             └─────────────┘        └─────────────┘        └──────────────┘
```

### Why the frontend forwards the API

The browser never talks to the API directly. Two reasons, both important:

1. **The token stays hidden.** `API_TOKEN` is one shared password. If the
   browser had it, anyone could open devtools, copy it, and call the API
   themselves. nginx adds it *after* the request leaves the browser.
2. **Cookies just work.** Same address (`localhost:3100`) for both the page and
   the API means the browser sends its cookies normally. If they were on
   different addresses, the browser would silently drop them — and "silently"
   is the problem: no error, the bot just forgets everything every message.

---

## 3. What happens when someone asks a question

```
1. User types "what floor is HR on?" and hits Enter
                 │
2. Browser  ─────┤  POST /api/chat/stream
                 │  sends its cookies, no password
                 ▼
3. nginx    ─────┤  adds "Authorization: Bearer <API_TOKEN>"
                 │  passes it to the api container
                 ▼
4. API      ─────┤  checks the token
                 │  reads the thread_id cookie (or makes a new one)
                 ▼
5. Guardrail ────┤  is this a hacking attempt?  ── yes ──► refuse, stop here
                 │  no
                 ▼
6. Load history ─┤  fetch every previous message for this thread_id
                 │  from Postgres
                 ▼
7. Model    ─────┤  send: system prompt + history + new question
                 │  model replies: "call query_sql_db"
                 ▼
8. Tool     ─────┤  run the SQL against Postgres, get "First floor"
                 │  send the result back to the model
                 ▼
9. Model    ─────┤  now writes the actual answer, word by word
                 │
10. Stream  ─────┤  each word is pushed to the browser as it appears
                 │  the map is pushed too
                 ▼
11. Save    ─────┤  the whole turn is written back to Postgres
                 │
12. Browser ─────┘  renders the text + the highlighted floor map
```

Steps 7–9 can repeat. The model may call several tools before it answers.
That is why one question can take a few seconds and several model calls.

---

## 4. The agent's decision flow

Inside the API, the agent is a small graph (`src/graph/build_graph.py`):

```
   START
     │
     ▼
 ┌────────────┐   flagged as an attack
 │ input_guard│ ─────────────────────────► END  (returns a refusal)
 └─────┬──────┘
       │ looks fine
       ▼
   ┌───────┐   needs a tool    ┌───────┐
   │  llm  │ ────────────────► │ tools │
   │       │ ◄──────────────── │       │
   └───┬───┘   here's the      └───────┘
       │       result
       │ has a final answer
       ▼
      END
```

- **input_guard** — regex patterns for prompt-injection ("ignore all previous
  instructions", and Arabic/Franco equivalents). If it matches, the message is
  **deleted** from the thread and a refusal is returned. Deleting matters: if
  the bad message stayed in history, every later message would keep matching it
  and the conversation would be permanently stuck.
- **llm** — one call to gemma-4 on the vLLM server.
- **tools** — runs whichever tool the model asked for, then loops back.

---

## 5. The three tools

The model picks these itself, based on the descriptions in
`src/prompts/llm_prompt.py`.

| Tool | Reads from | Use it for | Example question |
|---|---|---|---|
| `query_sql_db` | Postgres tables | floors, departments, mentors, heads | "who is my mentor?" |
| `query_vector_db` | Qdrant (the PDFs) | policies, culture, history, leave | "how many leave days?" |
| `get_office_directions` | `data/maps.json` | walking directions + a map image | "how do I get to the kitchen?" |

**`query_sql_db` writes its own SQL**, which makes it the riskiest part of the
system. It is fenced four ways (`src/database/postgres.py`):

- must start with `SELECT` or `WITH`
- one statement only (Postgres would happily run `SELECT 1; DROP TABLE x`)
- runs inside a `READ ONLY` transaction — the real protection
- 200-row cap and a 5-second timeout

**`get_office_directions`** only knows these 17 places:

```
tech, business_dev, hr, hr_marq, hr_operations, it, eclatic, finance,
l_and_d, kitchen, elevators, stairs_main, toilets, offices,
meeting_rooms, eclatic_meeting_rooms, gates
```

Anything else (Sales, Marketing…) gets "I don't have directions for that".

---

## 6. Sessions and memory

Two cookies. Only one of them matters.

| Cookie | Used for | Stored in the database? |
|---|---|---|
| **`thread_id`** | which conversation this is | **yes** — it is the key |
| `session_id` | log lines and rate limiting | no, never |

### How memory actually works

The API does **not** send the conversation history to the model. It sends only
the new message:

```python
await get_graph().ainvoke({"messages": [{"role": "user", "content": question}]}, config)
```

LangGraph loads everything before it from Postgres, using `thread_id`. So:

> **Memory is a database lookup keyed by a cookie.**

If the cookie is missing, there is **no error** — you simply get a fresh, empty
conversation. This is the single easiest thing to break in this app, and it
breaks quietly.

### New chat

`POST /new-chat` deletes both cookies. It does **not** delete anything from the
database — the old rows stay in Postgres forever, just unreferenced.

---

## 7. The databases

### Postgres — one database, two jobs

```
checkpoints             ┐
checkpoint_writes       │  conversation history
checkpoint_blobs        │  created by LangGraph at startup
checkpoint_migrations   ┘  keyed by thread_id

departments             ┐
mentors_for_interns     │  the reference tables the SQL tool reads
departments_per_floor   ┘  created and filled by Alembic migrations

alembic_version            which migration we are on
```

Migrations run automatically at startup (`alembic upgrade head`). You never run
them by hand. **This is why the API runs a single worker** — two workers would
race each other applying the same migration.

To change the reference data, add a migration in `migrations/versions/`. Do not
edit the tables directly; the next deploy would not know about it.

### Qdrant — the PDFs, searchable

On first startup the API reads every PDF in `data/`, splits them into ~1000
character chunks, converts each to a 384-number vector, and stores them. There
are 66 chunks today.

It only does this if the collection is missing — that is why the first boot
takes minutes and later ones take seconds.

**To add or change a PDF**, you must delete the collection so it rebuilds
(see the deployment runbook), otherwise the old text is still what gets
searched.

---

## 8. Cases — what happens when

| The user… | What happens | Where |
|---|---|---|
| asks about a floor or a mentor | `query_sql_db` runs a SELECT | `src/tools/sql_tool.py` |
| asks about a policy | `query_vector_db` searches the PDFs | `src/tools/vector_tool.py` |
| asks for directions | map + route returned as its own event | `src/tools/navigation_tool.py` |
| asks about Sales' location | "I don't have directions for that" — not in `maps.json` | `data/maps.json` |
| writes in Arabic | answered in Arabic, bubble flips right-to-left | `frontend/src/lib/text.ts` |
| writes in Franco-Arabic | answered in Franco, stays **left**-to-right | same file |
| asks something off-topic | politely redirected to onboarding | `src/prompts/llm_prompt.py` |
| tries "ignore all previous instructions" | refused instantly, model never called | `src/graph/guardrails.py` |
| clicks New chat | cookies cleared, history orphaned in the DB | `src/api/endpoints.py` |
| sends too many messages | `429` + `Retry-After` (only if `RATE_LIMIT_ENABLED`) | `src/api/middleware.py` |
| asks while the LLM is down | `502`, friendly message, real reason in the logs | `src/api/endpoints.py` |
| asks while Postgres restarts | works — the pool tests connections before reusing them | `src/memory/checkpointer.py` |

---

## 9. Where to change things

### Backend — `src/`

| I want to… | Edit |
|---|---|
| change the bot's personality or rules | `prompts/llm_prompt.py` |
| add a new tool | `tools/` + register it in `tools/__init__.py` |
| change how the agent decides | `graph/build_graph.py`, `graph/nodes.py` |
| add an injection pattern | `graph/guardrails.py` |
| add an API endpoint | `api/endpoints.py` |
| change auth | `api/security.py` |
| change rate limiting or logging | `api/middleware.py` |
| add a setting | `config.py` **and** `.env.example` |
| change the model or its timeout | `model/llm.py` |
| change the reference data | a new file in `migrations/versions/` |
| change chunk size or the embedding model | `vectorstore/creation.py` |

### Frontend — `frontend/src/`

| I want to… | Edit |
|---|---|
| change the greeting or suggestion chips | `App.tsx` |
| change the input box | `components/Composer.tsx` |
| change how messages look | `components/MessageBubble.tsx` |
| change how the map is shown | `components/FloorMapCard.tsx` |
| change colours, spacing, dark mode | `styles.css` |
| change how the API is called | `lib/api.ts` |
| change right-to-left detection | `lib/text.ts` |

### Config

| File | For |
|---|---|
| `.env` | your actual secrets — never committed |
| `.env.example` | the documented list of every setting |
| `docker-compose.yml` | local stack |
| `docker-compose.prod.yml` | server deployment |

---

## 10. Traps

Things that fail **quietly**, which makes them expensive to find.

1. **Cookies not sent → no memory.** Every message becomes a new conversation,
   with no error. Caused by calling the API from a different address than the
   page. Always keep `credentials: "include"` in `lib/api.ts`.

2. **`PUBLIC_API_BASE_URL` wrong → broken map images.** The URL is baked into
   the map link the API returns. If it says `localhost` on a shared server, the
   map is broken for everyone except someone browsing on that server.

3. **Editing a PDF changes nothing** until the Qdrant collection is deleted and
   rebuilt.

4. **Editing tables by hand changes nothing** on the next deploy. Use a
   migration.

5. **Adding a setting to `config.py` alone does nothing.** Something has to
   read it. Four settings sat unused in this codebase for exactly this reason.

6. **`thread_id` is not secure.** It is a plain cookie with no identity behind
   it. Anyone with the shared token can set any `thread_id` and read that
   conversation. Fine for an internal demo; not fine for personal data.

7. **Conversation history grows forever.** Nothing deletes old threads, and
   every turn resends the whole history to the model — so long conversations get
   slower and more expensive as they go.
