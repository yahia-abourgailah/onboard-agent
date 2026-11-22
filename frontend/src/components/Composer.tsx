import { useEffect, useRef, type FormEvent, type KeyboardEvent } from "react";

interface Props {
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
  onStop: () => void;
  busy: boolean;
}

const MAX_HEIGHT = 168;

const PLACEHOLDER = "Ask a question";

export function Composer({ value, onChange, onSubmit, onStop, busy }: Props) {
  const ref = useRef<HTMLTextAreaElement>(null);

  // Grow with the content, then scroll — a fixed single line hides the start of
  // a long question while you are still writing it.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT)}px`;
  }, [value]);

  useEffect(() => {
    if (!busy) ref.current?.focus();
  }, [busy]);

  function submit(e?: FormEvent) {
    e?.preventDefault();
    if (!busy && value.trim()) onSubmit();
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends; Shift+Enter is a newline. IME composition must not submit
    // mid-word, which matters for Arabic input.
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  return (
    <form className="composer" onSubmit={submit}>
      <textarea
        ref={ref}
        rows={1}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKeyDown}
        placeholder={PLACEHOLDER}
        aria-label="Message"
        disabled={busy}
      />
      {busy ? (
        <button type="button" className="btn btn--stop" onClick={onStop}>
          Stop
        </button>
      ) : (
        <button type="submit" className="btn btn--primary" disabled={!value.trim()}>
          Send
        </button>
      )}
    </form>
  );
}
