import { useEffect, useMemo, useRef, useState } from "react";
import type { Anchor, AskBody, QANode } from "../lib/api";
import { Answer, AutoTextarea } from "./shared";

interface Props {
  nodeId: string;
  nodes: QANode[];
  anchor: Anchor | null;
  streaming: Record<string, string>;
  busy: boolean;
  onAsk: (body: AskBody, onCreated: (nodeId: string) => void) => void;
  onNavigate: (nodeId: string) => void;
  onClose: () => void;
  onPage: (page: number) => void;
  onRegenerate: (nodeId: string) => void;
}

type Mode = "followup" | "branch";

/** Full-size reading view for one answer: read comfortably, move around the tree, keep asking. */
export function AnswerModal({ nodeId, nodes, anchor, streaming, busy, onAsk, onNavigate, onClose, onPage, onRegenerate }: Props) {
  const byId = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);
  const node = byId.get(nodeId);
  const panelRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);

  const path = useMemo(() => {
    const out: QANode[] = [];
    for (let n = node; n; n = n.parent_id ? byId.get(n.parent_id) : undefined) out.unshift(n);
    return out;
  }, [node, byId]);
  const kids = nodes.filter((n) => n.parent_id === nodeId);
  const hasFollowup = kids.some((k) => k.relation === "followup");

  const [mode, setMode] = useState<Mode>(hasFollowup ? "branch" : "followup");
  const [question, setQuestion] = useState("");
  useEffect(() => {
    setMode(hasFollowup ? "branch" : "followup");
    setQuestion("");
    bodyRef.current?.scrollTo({ top: 0 });
  }, [nodeId, hasFollowup]);

  // Escape closes; focus the panel so keyboard scrolling works right away.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    panelRef.current?.focus();
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
    };
  }, [onClose]);

  // Follow the stream while a new answer is being written.
  const text = node ? (node.status === "answering" ? (streaming[node.id] ?? "") : node.answer) : "";
  useEffect(() => {
    if (node?.status === "answering" && bodyRef.current) bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
  }, [text, node?.status]);

  if (!node) return null;

  const submit = () => {
    const q = question.trim();
    if (!q || busy) return;
    onAsk({ question: q, parent_id: node.id, relation: mode }, onNavigate);
    setQuestion("");
  };

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-label="Reading view" ref={panelRef} tabIndex={-1}>
        <header className="modal-head">
          <nav className="crumbs" aria-label="Questions leading here">
            {anchor && (
              <button type="button" className="page-chip" onClick={() => onPage(anchor.page)} title="Show in the PDF">
                p. {anchor.page}
              </button>
            )}
            {path.map((p, i) => (
              <span key={p.id} className="crumb">
                {i > 0 && <span className="sep">{p.relation === "branch" ? "↳" : "›"}</span>}
                {p.id === node.id ? (
                  <span className="current">{short(p.question)}</span>
                ) : (
                  <button type="button" className="link-btn" onClick={() => onNavigate(p.id)}>
                    {short(p.question)}
                  </button>
                )}
              </span>
            ))}
          </nav>
          <button type="button" className="icon-btn close" onClick={onClose} aria-label="Close reading view" title="Close (Esc)">
            ×
          </button>
        </header>

        <div className="modal-body" ref={bodyRef}>
          {path.length === 1 && anchor && (
            <div className="modal-selection">
              {anchor.kind === "area" ? <img src={`/api/anchors/${anchor.id}/image`} alt="Selected area" /> : <blockquote>{anchor.quote}</blockquote>}
            </div>
          )}
          <h2 className="modal-question">{node.question}</h2>
          <div className="reading modal-answer">
            {text ? <Answer text={text} onPage={onPage} /> : <p className="thinking">Thinking…</p>}
            {node.status === "error" && (
              <p className="error">
                {node.error}{" "}
                <button type="button" className="link" onClick={() => onRegenerate(node.id)}>
                  Try again
                </button>
              </p>
            )}
          </div>
          {node.model && node.status === "done" && <p className="qa-meta left">Answered by {node.model}</p>}

          {kids.length > 0 && (
            <section className="next-steps">
              <h3>Asked from here</h3>
              <ul>
                {kids.map((k) => (
                  <li key={k.id}>
                    <button type="button" className="next-link" onClick={() => onNavigate(k.id)}>
                      <span className="next-kind">{k.relation === "branch" ? "New direction" : "Follow-up"}</span>
                      {k.question}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>

        <footer className="modal-ask">
          <div className="segmented" role="radiogroup" aria-label="Where to ask">
            <button type="button" role="radio" aria-checked={mode === "followup"} disabled={hasFollowup} className={mode === "followup" ? "on" : ""} onClick={() => setMode("followup")} title={hasFollowup ? "This thread already continues below; ask in a new direction or open the follow-up" : ""}>
              Follow-up
            </button>
            <button type="button" role="radio" aria-checked={mode === "branch"} className={mode === "branch" ? "on" : ""} onClick={() => setMode("branch")}>
              + New direction
            </button>
          </div>
          <form
            className="modal-ask-row"
            onSubmit={(e) => {
              e.preventDefault();
              submit();
            }}
          >
            <AutoTextarea
              value={question}
              onChange={setQuestion}
              onSubmit={submit}
              maxHeight={160}
              placeholder={mode === "followup" ? "Ask a follow-up to continue this thread…" : "Ask about this answer in a new direction…"}
              autoFocus
            />
            <button type="submit" disabled={!question.trim() || busy || node.status === "answering"}>
              Ask
            </button>
          </form>
        </footer>
      </div>
    </div>
  );
}

function short(q: string): string {
  return q.length > 42 ? `${q.slice(0, 40)}…` : q;
}
