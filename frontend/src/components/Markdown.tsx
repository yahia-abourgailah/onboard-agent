import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/**
 * The model answers in Markdown — bold names, bulleted mentor lists, tables.
 * Rendered rather than shown raw, or users read literal `**Amira Habib**`.
 *
 * Raw HTML is deliberately NOT enabled (no rehype-raw): the reply is model
 * output shaped partly by retrieved documents, so it is untrusted, and
 * react-markdown escapes HTML by default.
 */
export function Markdown({ children }: { children: string }) {
  return (
    <div className="prose">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          // Any link the model emits opens safely, and never as an inline image
          // — the system prompt forbids URLs in replies, but defence in depth.
          a: ({ children, ...props }) => (
            <a {...props} target="_blank" rel="noopener noreferrer nofollow">
              {children}
            </a>
          ),
          img: () => null,
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
