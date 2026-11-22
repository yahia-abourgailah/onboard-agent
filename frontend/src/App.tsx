import { useCallback, useEffect, useRef, useState } from "react";
import { Composer } from "./components/Composer";
import { MessageBubble } from "./components/MessageBubble";
import { newChat, streamChat } from "./lib/api";
import { dirFor } from "./lib/text";
import { ApiError, type FloorMap, type Message } from "./lib/types";

// One prompt per language the agent answers in, so the three are visibly on
// offer rather than implied. `dir` is set per chip from its own text: the
// Arabic one needs RTL, the Franco-Arabic one is latin and must not flip.
const SUGGESTIONS = [
  "What floor is HR on?",
  "fi eh floor el tech?",
  "كام يوم إجازة سنوية ليا؟",
  "Who is my mentor?",
];

const GREETING =
  "Hi! I'm **TAI's Compass** — your onboarding assistant.\n\n" +
  "I can help you find departments and facilities, explain company policies, " +
  "and tell you who your mentor is.";

let seq = 0;
const nextId = () => `m${++seq}`;

export default function App() {
  const [messages, setMessages] = useState<Message[]>([
    { id: nextId(), role: "assistant", text: GREETING },
  ]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const pinnedRef = useRef(true);

  // Follow the stream, but stop hijacking the scrollbar the moment the user
  // scrolls up to re-read something.
  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    const onScroll = () => {
      pinnedRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    if (pinnedRef.current) bottomRef.current?.scrollIntoView({ block: "end" });
  }, [messages]);

  const patch = useCallback((id: string, change: Partial<Message>) => {
    setMessages((prev) => prev.map((m) => (m.id === id ? { ...m, ...change } : m)));
  }, []);

  const send = useCallback(async () => {
    const prompt = draft.trim();
    if (!prompt || busy) return;

    const replyId = nextId();
    setMessages((prev) => [
      ...prev,
      { id: nextId(), role: "user", text: prompt },
      { id: replyId, role: "assistant", text: "", pending: true },
    ]);
    setDraft("");
    setBusy(true);
    pinnedRef.current = true;

    const controller = new AbortController();
    abortRef.current = controller;

    let text = "";
    let map: FloorMap | undefined;

    try {
      for await (const event of streamChat(prompt, controller.signal)) {
        switch (event.type) {
          case "token":
            text += event.content;
            patch(replyId, { text, pending: false });
            break;
          case "floor_map":
            map = { destination: event.destination, url: event.url, route: event.route };
            patch(replyId, { floorMap: map });
            break;
          case "error":
            patch(replyId, { error: event.detail, pending: false });
            break;
          // `usage` and `done` carry no user-visible content. Unknown types are
          // ignored on purpose so a new event type is not a breaking change.
          default:
            break;
        }
      }

      if (!text && !map) {
        patch(replyId, {
          error: "The assistant returned an empty answer. Try rephrasing your question.",
          pending: false,
        });
      }
    } catch (err) {
      if (controller.signal.aborted) {
        // Deliberate stop: keep whatever streamed in, drop the typing dots.
        patch(replyId, { pending: false, ...(text ? {} : { error: "Stopped." }) });
      } else if (err instanceof ApiError) {
        patch(replyId, { error: err.message, pending: false });
      } else {
        patch(replyId, {
          error: "Could not reach the assistant. Check your connection and try again.",
          pending: false,
        });
      }
    } finally {
      abortRef.current = null;
      setBusy(false);
    }
  }, [draft, busy, patch]);

  const stop = useCallback(() => abortRef.current?.abort(), []);

  const reset = useCallback(async () => {
    abortRef.current?.abort();
    try {
      await newChat();
    } catch {
      // The local thread is cleared regardless; a failed reset only means the
      // server still holds history it will no longer be asked about.
    }
    seq = 0;
    setMessages([{ id: nextId(), role: "assistant", text: GREETING }]);
    setDraft("");
  }, []);

  return (
    <div className="app">
      <header className="header">
        <div className="brand">
          <span className="logo" aria-hidden="true">TAI</span>
          <div>
            <h1>TAI's Compass</h1>
            <p>Onboarding assistant · The Address Investments</p>
          </div>
        </div>
        <button className="btn" onClick={reset} disabled={busy}>
          New chat
        </button>
      </header>

      <main className="messages" ref={listRef}>
        <div className="messages__inner">
          {messages.map((m) => (
            <MessageBubble key={m.id} message={m} />
          ))}
          {/* Streamed text is announced politely rather than per token, so a
              screen reader is not interrupted on every chunk. */}
          <div className="sr-only" aria-live="polite" aria-atomic="true">
            {busy ? "Assistant is replying" : ""}
          </div>
          <div ref={bottomRef} />
        </div>
      </main>

      <footer className="footer">
        <div className="footer__inner">
          {messages.length <= 1 && (
            <div className="suggestions">
              {SUGGESTIONS.map((s) => (
                <button
                  key={s}
                  className="chip"
                  dir={dirFor(s)}
                  onClick={() => setDraft(s)}
                  disabled={busy}
                >
                  {s}
                </button>
              ))}
            </div>
          )}
          <Composer
            value={draft}
            onChange={setDraft}
            onSubmit={send}
            onStop={stop}
            busy={busy}
          />
          <p className="disclaimer">
            Answers come from company documents. Check with HR or your mentor before
            acting on anything important.
          </p>
        </div>
      </footer>
    </div>
  );
}
