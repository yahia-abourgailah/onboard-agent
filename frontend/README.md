# Frontend

React + TypeScript SPA, built with Vite, served in production by nginx.

## Why nginx proxies the API

The browser never talks to the API directly. nginx serves this bundle **and**
proxies `/api/` to the API container, attaching the bearer token itself
(`nginx.conf.template`). That buys two things:

1. **The token stays out of the browser.** `API_TOKEN` is a single shared
   credential, not a per-user login. Anything shipped to a client is readable in
   devtools, so a browser-side token would give every visitor full API access.
2. **No CORS.** Same origin means the httpOnly `session_id` / `thread_id`
   cookies are sent normally. Cross-origin, they are dropped unless
   `CORS_ALLOW_ORIGINS` is exactly right — and when it is wrong the failure is
   silent: every message starts a new conversation with no memory.

`npm run dev` reproduces both (`vite.config.ts` proxies `/api` and injects the
same token, read from the repo's `.env` in Node — never through `VITE_*`, which
is inlined into the client bundle).

## Develop

```bash
docker compose up -d --wait postgres qdrant api   # or run the API on the host
npm install
npm run dev          # http://localhost:5173
```

```bash
npm run typecheck
npm run build        # tsc -b && vite build -> dist/
```

## Layout

```
src/
  App.tsx                  conversation state, streaming, error handling
  lib/api.ts               fetch + SSE parsing; the /chat/stream contract
  lib/types.ts             StreamEvent union, Message, ApiError
  lib/text.ts              RTL detection (by script, not language)
  components/
    Composer.tsx           auto-growing input, Enter-to-send, IME-safe
    MessageBubble.tsx      user/assistant/error bubbles
    Markdown.tsx           renders model Markdown; raw HTML deliberately off
    FloorMapCard.tsx       the floor_map event, with a load-failure fallback
```

## Things that are easy to break

- **`credentials: "include"` on every call.** Drop it and conversation memory
  disappears without an error.
- **`EventSource` cannot be used.** `/chat/stream` is a POST and needs a header;
  `EventSource` only issues GET.
- **RTL is decided by script, not language.** Franco-Arabic ("fein el HR?") is
  Arabic written in latin letters and must stay left-to-right.
- **Unknown stream event types must be ignored**, not treated as errors, so the
  API can add events without breaking this client.
- **Raw HTML stays disabled in Markdown.** Replies are model output shaped by
  retrieved documents — untrusted.
