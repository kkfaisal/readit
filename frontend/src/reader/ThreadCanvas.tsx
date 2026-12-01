import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Anchor, AskBody, NewAnchor, QANode } from "../lib/api";
import { Answer, AutoTextarea, ExpandIcon } from "./shared";
import { FULL, TILES, edgePath, layoutTree } from "./treeLayout";

export type CanvasView = "tiles" | "answers";

interface Props {
  paperId: string;
  anchor: Anchor | null;
  pending: NewAnchor | null;
  nodes: QANode[];
  streaming: Record<string, string>;
  busy: boolean;
  onAsk: (body: AskBody) => void;
  onAskPending: (question: string) => void;
  onCancelPending: () => void;
  onRegenerate: (nodeId: string) => void;
  onDeleteNode: (nodeId: string) => void;
  onDeleteAnchor: (anchorId: string) => void;
  onPage: (page: number) => void;
  onOpenNode: (nodeId: string) => void;
  view: CanvasView;
}

const SUGGESTIONS_TEXT = ["Explain this in simple words", "Why does this matter?", "Give me an everyday example"];
const SUGGESTIONS_AREA = ["What does this show?", "What is the main takeaway?", "Explain each part"];

export function ThreadCanvas(props: Props) {
  const { anchor, pending, nodes } = props;

  if (pending) return <PendingQuestion {...props} pending={pending} />;
  if (!anchor) {
    return (
      <div className="canvas-empty">
        <div className="empty-mark" aria-hidden>
          ?
        </div>
        <h2>Ask about anything in the paper</h2>
        <ol className="steps">
          <li>
            <span>1</span>
            <div>
              <strong>Select text</strong> in the PDF, then click <em>Ask about this</em>.
            </div>
          </li>
          <li>
            <span>2</span>
            <div>
              For a figure, table or formula, use <strong>Select area</strong> and drag a box around it.
            </div>
          </li>
          <li>
            <span>3</span>
            <div>
              Ask <strong>follow-ups</strong> below an answer, or click <strong>+</strong> beside it to explore in a new direction.
            </div>
          </li>
        </ol>
        <p className="muted">Everything you ask is saved. Click any highlight in the PDF to come back to it.</p>
      </div>
    );
  }

  const children = new Map<string | null, QANode[]>();
  for (const n of nodes) children.set(n.parent_id, [...(children.get(n.parent_id) ?? []), n]);
  const roots = (children.get(null) ?? []).filter((n) => n.anchor_id === anchor.id);

  return (
    <div className={`canvas view-${props.view}`}>
      <Tree roots={roots} childrenOf={children} {...props} anchor={anchor} />
    </div>
  );
}

// ------------------------------------------------------------------ selection header

function SelectionCard({ anchor, onPage, onDelete, compact }: { anchor: Anchor; onPage: (p: number) => void; onDelete: () => void; compact?: boolean }) {
  return (
    <div className={`selection-card in-tree ${compact ? "compact" : ""}`}>
      <span className="selection-label">From the paper</span>
      <button type="button" className="page-chip" onClick={() => onPage(anchor.page)} title="Show in the PDF">
        p. {anchor.page}
      </button>
      {anchor.kind === "area" ? (
        <img src={`/api/anchors/${anchor.id}/image`} alt={`Selected area on page ${anchor.page}`} />
      ) : (
        <blockquote>{anchor.quote}</blockquote>
      )}
      <button
        type="button"
        className="icon-btn danger"
        title="Delete this selection and its questions"
        aria-label="Delete this selection and its questions"
        onClick={() => window.confirm("Delete this selection and all questions about it?") && onDelete()}
      >
        <svg width="15" height="15" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <path d="M3 4.5h10M6.5 4.5V3h3v1.5M5 4.5l.6 8.5h4.8l.6-8.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
    </div>
  );
}

// ------------------------------------------------------------------ new selection

function PendingQuestion({ pending, busy, onAskPending, onCancelPending }: Props & { pending: NewAnchor }) {
  const [question, setQuestion] = useState("");
  const suggestions = pending.kind === "area" ? SUGGESTIONS_AREA : SUGGESTIONS_TEXT;
  const submit = (q: string) => q.trim() && !busy && onAskPending(q.trim());
  return (
    <div className="canvas">
      <div className="selection-card pending">
        <span className="page-chip">p. {pending.page}</span>
        {pending.kind === "area" && pending.image ? <img src={pending.image} alt="Selected area" /> : <blockquote>{pending.quote}</blockquote>}
      </div>
      <form
        className="ask-card"
        onSubmit={(e) => {
          e.preventDefault();
          submit(question);
        }}
      >
        <AutoTextarea value={question} onChange={setQuestion} onSubmit={() => submit(question)} placeholder="What would you like to know about this?" autoFocus />
        <div className="chips">
          {suggestions.map((s) => (
            <button key={s} type="button" className="chip" onClick={() => submit(s)} disabled={busy}>
              {s}
            </button>
          ))}
        </div>
        <div className="row end">
          <button type="button" className="ghost" onClick={onCancelPending}>
            Cancel
          </button>
          <button type="submit" disabled={!question.trim() || busy}>
            Ask
          </button>
        </div>
      </form>
    </div>
  );
}

// ------------------------------------------------------------------ tree (measured layout + arrows)

interface TreeProps extends Props {
  roots: QANode[];
  childrenOf: Map<string | null, QANode[]>;
  anchor: Anchor;
}

function Tree(props: TreeProps) {
  const { roots, childrenOf } = props;
  const [branchDraft, setBranchDraft] = useState<string | null>(null);
  const [heights, setHeights] = useState<Record<string, number>>({});
  const observer = useRef<ResizeObserver | null>(null);

  // Measure every box; the layout uses real heights so nothing overlaps or leaves gaps.
  if (!observer.current && typeof ResizeObserver !== "undefined") {
    observer.current = new ResizeObserver((entries) => {
      setHeights((prev) => {
        let next = prev;
        for (const entry of entries) {
          const el = entry.target as HTMLElement;
          const key = el.dataset.hkey; // "<view>:<item key>": each view keeps its own sizes
          const h = Math.round(el.offsetHeight);
          if (key && Math.abs((prev[key] ?? 0) - h) > 1) {
            if (next === prev) next = { ...prev };
            next[key] = h;
          }
        }
        return next;
      });
    });
  }
  useEffect(() => () => observer.current?.disconnect(), []);
  const measure = useCallback((el: HTMLDivElement | null) => {
    if (el) observer.current?.observe(el);
  }, []);

  const tiles = props.view === "tiles";
  const viewHeights = useMemo(() => {
    const prefix = `${props.view}:`;
    const out: Record<string, number> = {};
    for (const [k, v] of Object.entries(heights)) if (k.startsWith(prefix)) out[k.slice(prefix.length)] = v;
    return out;
  }, [heights, props.view]);
  const layout = useMemo(
    () =>
      layoutTree(roots, childrenOf, viewHeights, {
        geometry: tiles ? TILES : FULL,
        anchorId: props.anchor.id,
        branchDraft: tiles ? null : branchDraft,
        withAsk: !tiles,
      }),
    [roots, childrenOf, viewHeights, branchDraft, tiles, props.anchor.id],
  );
  const kidsCount = (id: string) => childrenOf.get(id)?.length ?? 0;
  const byKey = new Map(layout.placed.map((p) => [p.item.key, p]));

  return (
    <div className="tree" style={{ width: layout.width, height: layout.height }}>
      <svg className="tree-edges" width={layout.width} height={layout.height} aria-hidden>
        <defs>
          {(["followup", "branch"] as const).map((kind) => (
            <marker key={kind} id={`arrow-${kind}`} viewBox="0 0 12 12" refX="10" refY="6" markerWidth="7" markerHeight="7" markerUnits="strokeWidth" orient="auto-start-reverse">
              <path d="M 1 1.5 L 11 6 L 1 10.5 L 3.5 6 z" className={`arrowhead ${kind}`} />
            </marker>
          ))}
        </defs>
        {layout.edges.map((e) => {
          const from = byKey.get(e.from);
          const to = byKey.get(e.to);
          if (!from || !to) return null;
          return (
            <path
              key={e.key}
              d={edgePath(e, from, to)}
              className={`edge ${e.kind}`}
              markerEnd={`url(#arrow-${e.kind === "branch" ? "branch" : "followup"})`}
            />
          );
        })}
      </svg>
      {layout.placed.map(({ item, x, y, w }) => (
        <div key={`${props.view}-${item.key}`} ref={measure} data-key={item.key} data-hkey={`${props.view}:${item.key}`} className="tree-item" style={{ left: x, top: y, width: w }}>
          {item.kind === "anchor" ? (
            <SelectionCard anchor={props.anchor} onPage={props.onPage} onDelete={() => props.onDeleteAnchor(props.anchor.id)} compact={tiles} />
          ) : item.kind === "node" && tiles ? (
            <QATile node={item.node} childCount={kidsCount(item.node.id)} onOpen={() => props.onOpenNode(item.node.id)} />
          ) : item.kind === "node" ? (
            <QABox
              node={item.node}
              {...props}
              onBranch={() => setBranchDraft(branchDraft === item.node.id ? null : item.node.id)}
              branching={branchDraft === item.node.id}
            />
          ) : item.kind === "ask" ? (
            <AskBox
              placeholder="Ask a follow-up…"
              busy={props.busy}
              compact
              onSubmit={(q) => props.onAsk({ question: q, parent_id: item.parentId, relation: "followup" })}
            />
          ) : (
            <AskBox
              placeholder="Ask about this answer…"
              busy={props.busy}
              autoFocus
              onCancel={() => setBranchDraft(null)}
              onSubmit={(q) => {
                props.onAsk({ question: q, parent_id: item.parentId, relation: "branch" });
                setBranchDraft(null);
              }}
            />
          )}
        </div>
      ))}
    </div>
  );
}

/** Overview tile: just the question, so the whole path of questions fits on screen. */
function QATile({ node, childCount, onOpen }: { node: QANode; childCount: number; onOpen: () => void }) {
  const preview = node.answer.replace(/\s+/g, " ").slice(0, 220);
  return (
    <button type="button" className={`qa-tile ${node.status} rel-${node.relation}`} id={`qa-${node.id}`} onClick={onOpen} title={preview ? `${preview}…` : undefined}>
      <span className="q-badge" aria-hidden>
        {node.relation === "branch" ? "↳" : "Q"}
      </span>
      <span className="tile-text">{node.question}</span>
      <span className="tile-meta">
        {node.status === "answering" ? (
          <span className="tile-live">answering…</span>
        ) : node.status === "error" ? (
          <span className="error">failed</span>
        ) : (
          <>
            {node.pages.length > 0 && <span>p. {node.pages.slice(0, 3).join(", ")}</span>}
            {childCount > 0 && <span>{childCount} more</span>}
          </>
        )}
      </span>
    </button>
  );
}

function QABox({ node, streaming, onRegenerate, onDeleteNode, onPage, onOpenNode, onBranch, branching }: Props & { node: QANode; onBranch: () => void; branching: boolean }) {
  const text = node.status === "answering" ? (streaming[node.id] ?? "") : node.answer;
  const bodyRef = useRef<HTMLDivElement>(null);
  const [overflowing, setOverflowing] = useState(false);
  const [atEnd, setAtEnd] = useState(false);

  // Know whether the answer is taller than the box, to show the fade and "Read full answer".
  useLayoutEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    setOverflowing(el.scrollHeight > el.clientHeight + 4);
  }, [text]);

  // While streaming, keep the newest text in view.
  useEffect(() => {
    const el = bodyRef.current;
    if (el && node.status === "answering") el.scrollTop = el.scrollHeight;
  }, [text, node.status]);

  return (
    <article className={`qa-box ${node.status} rel-${node.relation}`} id={`qa-${node.id}`}>
      <header className="qa-question">
        <span className="q-badge" aria-hidden>
          {node.relation === "branch" ? "↳" : "Q"}
        </span>
        <h3>
          <button type="button" className="q-text" onClick={() => onOpenNode(node.id)} title="Open in reading view">
            {node.question}
          </button>
        </h3>
        <div className="qa-actions">
          <button type="button" className="icon-btn" onClick={() => onOpenNode(node.id)} title="Open in reading view" aria-label="Open in reading view">
            <ExpandIcon />
          </button>
          <button
            type="button"
            className="icon-btn"
            aria-label="Delete this question and everything asked from it"
            title="Delete"
            onClick={() => window.confirm("Delete this question, its answer and everything asked from it?") && onDeleteNode(node.id)}
          >
            ×
          </button>
        </div>
      </header>
      <div
        ref={bodyRef}
        className={`qa-answer reading ${overflowing && !atEnd ? "fade" : ""}`}
        tabIndex={0}
        aria-label="Answer"
        onScroll={(e) => {
          const el = e.currentTarget;
          setAtEnd(el.scrollTop + el.clientHeight >= el.scrollHeight - 8);
        }}
      >
        {text ? <Answer text={text} onPage={onPage} /> : node.status === "answering" ? <span className="thinking">Thinking…</span> : null}
        {node.status === "error" && (
          <p className="error small-text">
            {node.error ?? "The answer could not be completed."}{" "}
            <button type="button" className="link" onClick={() => onRegenerate(node.id)}>
              Try again
            </button>
          </p>
        )}
      </div>
      {node.status === "done" && (
        <footer className="qa-foot">
          <button type="button" className="link-btn" onClick={() => onOpenNode(node.id)}>
            {overflowing ? "Read full answer" : "Open"} <ExpandIcon />
          </button>
          {node.model && <span className="qa-meta">{node.model}</span>}
        </footer>
      )}
      {node.status === "done" && (
        <button
          type="button"
          className={`plus ${branching ? "open" : ""}`}
          onClick={onBranch}
          title="Ask about this answer in a new direction"
          aria-label="Ask about this answer in a new direction"
        >
          +
        </button>
      )}
    </article>
  );
}

function AskBox({ placeholder, busy, onSubmit, onCancel, autoFocus, compact }: { placeholder: string; busy: boolean; onSubmit: (q: string) => void; onCancel?: () => void; autoFocus?: boolean; compact?: boolean }) {
  const [q, setQ] = useState("");
  const submit = () => {
    if (!q.trim() || busy) return;
    onSubmit(q.trim());
    setQ("");
  };
  return (
    <form
      className={`ask-card ${compact ? "compact" : "branch-ask"}`}
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <AutoTextarea value={q} onChange={setQ} onSubmit={submit} placeholder={placeholder} autoFocus={autoFocus} />
      {(q || !compact) && (
        <div className="row end">
          {onCancel && (
            <button type="button" className="ghost" onClick={onCancel}>
              Cancel
            </button>
          )}
          <button type="submit" disabled={!q.trim() || busy}>
            Ask
          </button>
        </div>
      )}
    </form>
  );
}
