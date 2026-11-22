import { FloorMapCard } from "./FloorMapCard";
import { Markdown } from "./Markdown";
import { dirFor } from "../lib/text";
import type { Message } from "../lib/types";

export function MessageBubble({ message }: { message: Message }) {
  const mine = message.role === "user";

  if (message.error) {
    return (
      <div className="row row--assistant">
        <div className="bubble bubble--error" role="alert">
          {message.error}
        </div>
      </div>
    );
  }

  return (
    <div className={`row ${mine ? "row--user" : "row--assistant"}`}>
      <div className="stack">
        <div className={`bubble ${mine ? "bubble--user" : "bubble--assistant"}`} dir={dirFor(message.text)}>
          {mine ? (
            message.text
          ) : message.text ? (
            <Markdown>{message.text}</Markdown>
          ) : (
            <span className="typing" aria-label="Assistant is typing">
              <i /><i /><i />
            </span>
          )}
        </div>
        {message.floorMap && <FloorMapCard map={message.floorMap} />}
      </div>
    </div>
  );
}
