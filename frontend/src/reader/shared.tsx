import { useEffect, useRef } from "react";
import Markdown from "react-markdown";

/** An answer in Markdown, with "(p. 4)" citations turned into buttons that scroll the PDF. */
export function Answer({ text, onPage }: { text: string; onPage: (p: number) => void }) {
  const linked = text.replace(
    /\((pp?\.\s*(\d{1,4})(?:\s*[–-]\s*\d{1,4})?)\)/g,
    (_m, label: string, first: string) => `([${label}](#page-${first}))`,
  );
  return (
    <Markdown
      components={{
        a: ({ href, children }) =>
          href?.startsWith("#page-") ? (
            <button type="button" className="cite" onClick={() => onPage(Number(href.slice(6)))} title="Show this page">
              {children}
            </button>
          ) : (
            <a href={href} target="_blank" rel="noreferrer noopener">
              {children}
            </a>
          ),
      }}
    >
      {linked}
    </Markdown>
  );
}

/** Textarea that grows with its content; Enter sends, Shift+Enter adds a line. */
export function AutoTextarea({
  value,
  onChange,
  onSubmit,
  placeholder,
  autoFocus,
  maxHeight = 200,
}: {
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
  placeholder: string;
  autoFocus?: boolean;
  maxHeight?: number;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, maxHeight)}px`;
  }, [value, maxHeight]);
  return (
    <textarea
      ref={ref}
      rows={1}
      value={value}
      placeholder={placeholder}
      autoFocus={autoFocus}
      maxLength={2000}
      aria-label={placeholder}
      onChange={(e) => onChange(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          onSubmit();
        }
      }}
    />
  );
}

export function ExpandIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <path d="M9.5 2.5h4v4M6.5 13.5h-4v-4M13.5 2.5 9 7M2.5 13.5 7 9" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
