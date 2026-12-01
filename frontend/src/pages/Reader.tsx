import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, streamSSE, type AskBody, type NewAnchor, type QANode, type Threads } from "../lib/api";
import { PdfPane, type PdfPaneHandle } from "../reader/PdfPane";
import { AnswerModal } from "../reader/AnswerModal";
import { ThreadCanvas, type CanvasView } from "../reader/ThreadCanvas";

const VIEW_KEY = "readit.canvasView";
function savedView(): CanvasView {
  try {
    return localStorage.getItem(VIEW_KEY) === "answers" ? "answers" : "tiles";
  } catch {
    return "tiles";
  }
}

/** Scroll only the question canvas so a box is visible (scrollIntoView would also shift the page). */
function revealInCanvas(elementId: string) {
  const el = document.getElementById(elementId);
  const canvas = el?.closest<HTMLElement>(".canvas");
  if (!el || !canvas) return;
  const c = canvas.getBoundingClientRect();
  const r = el.getBoundingClientRect();
  let left = canvas.scrollLeft;
  let top = canvas.scrollTop;
  if (r.right > c.right) left += r.right - c.right + 24;
  else if (r.left < c.left) left -= c.left - r.left + 24;
  if (r.top < c.top) top -= c.top - r.top + 24;
  else if (r.top > c.bottom - 120) top += r.top - c.bottom + 200;
  canvas.scrollTo({ left, top, behavior: "smooth" });
}

const LEVELS = { new: "New to this", business: "Business reader", technical: "Technical" } as const;

export default function ReaderPage() {
  const { id = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const qc = useQueryClient();
  const pdfRef = useRef<PdfPaneHandle>(null);

  const paper = useQuery({ queryKey: ["paper", id], queryFn: () => api.paper(id) });
  const threads = useQuery({ queryKey: ["threads", id], queryFn: () => api.threads(id) });
  const profile = useQuery({ queryKey: ["profile"], queryFn: api.profile });

  const [pending, setPending] = useState<NewAnchor | null>(null);
  const [streaming, setStreaming] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const activeAnchorId = params.get("q");
  const setActive = useCallback(
    (anchorId: string | null) => {
      setParams(anchorId ? { q: anchorId } : {}, { replace: true });
      setPending(null);
    },
    [setParams],
  );

  const anchors = useMemo(() => threads.data?.anchors ?? [], [threads.data]);
  const nodes = threads.data?.nodes ?? [];
  const activeAnchor = anchors.find((a) => a.id === activeAnchorId) ?? null;

  // ---------------------------------------------------------------- asking (streamed)

  const updateThreads = (fn: (t: Threads) => Threads) =>
    qc.setQueryData<Threads>(["threads", id], (old) => fn(old ?? { anchors: [], nodes: [] }));

  const upsertNode = (node: QANode) =>
    updateThreads((t) => {
      const exists = t.nodes.some((n) => n.id === node.id);
      return { ...t, nodes: exists ? t.nodes.map((n) => (n.id === node.id ? node : n)) : [...t.nodes, node] };
    });

  const runStream = async (path: string, body: unknown, onCreated?: (nodeId: string) => void) => {
    setBusy(true);
    setError(null);
    let current: string | null = null;
    try {
      await streamSSE(path, body, (e) => {
        if (e.event === "node") {
          current = e.data.id;
          upsertNode(e.data);
          setStreaming((s) => ({ ...s, [e.data.id]: "" }));
          onCreated?.(e.data.id);
          requestAnimationFrame(() => revealInCanvas(`qa-${e.data.id}`));
        } else if (e.event === "delta" && current) {
          const nodeId = current;
          setStreaming((s) => ({ ...s, [nodeId]: (s[nodeId] ?? "") + e.data.text }));
        } else if (e.event === "done") {
          upsertNode(e.data);
          setStreaming((s) => {
            const { [e.data.id]: _done, ...rest } = s;
            return rest;
          });
        }
      });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      qc.invalidateQueries({ queryKey: ["threads", id] });
    }
  };

  const ask = (body: AskBody, onCreated?: (nodeId: string) => void) => runStream(`/papers/${id}/ask`, body, onCreated);
  const [modalNode, setModalNode] = useState<string | null>(null);
  useEffect(() => setModalNode(null), [activeAnchorId]);

  const [view, setViewState] = useState<CanvasView>(savedView);
  const setView = (v: CanvasView) => {
    setViewState(v);
    try {
      localStorage.setItem(VIEW_KEY, v);
    } catch {
      /* private mode: just don't remember */
    }
  };

  const askPending = async (question: string) => {
    if (!pending) return;
    setViewState("answers"); // watch the new answer arrive
    setBusy(true);
    try {
      const anchor = await api.createAnchor(id, pending);
      updateThreads((t) => ({ ...t, anchors: [...t.anchors, anchor] }));
      setActive(anchor.id);
      await runStream(`/papers/${id}/ask`, { question, anchor_id: anchor.id, relation: "root" });
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  const deleteNode = useMutation({ mutationFn: api.deleteNode, onSuccess: () => qc.invalidateQueries({ queryKey: ["threads", id] }) });
  const deleteAnchor = useMutation({
    mutationFn: api.deleteAnchor,
    onSuccess: () => {
      setActive(null);
      qc.invalidateQueries({ queryKey: ["threads", id] });
    },
  });
  const setLevel = useMutation({ mutationFn: api.setReadingLevel, onSuccess: () => qc.invalidateQueries({ queryKey: ["profile"] }) });

  // ---------------------------------------------------------------- render

  if (paper.isError) return <p className="error">This paper could not be found.</p>;
  const p = paper.data;
  const sortedAnchors = [...anchors].sort((a, b) => a.page - b.page || (a.rects[0]?.[1] ?? 0) - (b.rects[0]?.[1] ?? 0));
  const countFor = (anchorId: string) => nodes.filter((n) => n.anchor_id === anchorId).length;

  return (
    <div className="reader">
      <header className="reader-head">
        <Link to="/" className="muted">
          ← Library
        </Link>
        <h1 title={p?.title ?? ""}>{p?.title ?? "…"}</h1>
        <a className="muted small-text" href={`/api/papers/${id}/pdf`} target="_blank" rel="noreferrer">
          Download PDF
        </a>
      </header>
      <div className="reader-body">
        <PdfPane
          ref={pdfRef}
          url={`/api/papers/${id}/pdf`}
          anchors={anchors}
          activeAnchorId={activeAnchorId}
          pending={pending}
          onSelect={(sel) => {
            setPending(sel);
            setError(null);
          }}
          onOpenAnchor={(anchorId) => setActive(anchorId)}
        />
        <section className="thread-pane" aria-label="Your questions">
          <div className="thread-toolbar">
            <span className="pane-title">Questions</span>
            <select
              aria-label="Your questions in this paper"
              value={pending ? "__new" : (activeAnchorId ?? "")}
              onChange={(e) => (e.target.value === "" ? setActive(null) : e.target.value !== "__new" && setActive(e.target.value))}
            >
              <option value="">{anchors.length ? `Your questions (${anchors.length})` : "No questions yet"}</option>
              {pending && <option value="__new">New question…</option>}
              {sortedAnchors.map((a) => (
                <option key={a.id} value={a.id}>
                  p. {a.page} · {a.kind === "area" ? "Selected area" : `“${(a.quote ?? "").slice(0, 50)}${(a.quote?.length ?? 0) > 50 ? "…" : ""}”`} ({countFor(a.id)})
                </option>
              ))}
            </select>
            <div className="segmented small" role="radiogroup" aria-label="How to show questions">
              {(["tiles", "answers"] as const).map((v) => (
                <button
                  key={v}
                  type="button"
                  role="radio"
                  aria-checked={view === v}
                  className={view === v ? "on" : ""}
                  onClick={() => setView(v)}
                  title={v === "tiles" ? "Questions only, to see all paths at once" : "Questions with their answers"}
                >
                  {v === "tiles" ? "Overview" : "Answers"}
                </button>
              ))}
            </div>
            <span className="grow" />
            <label className="level" title="How answers are written">
              Level
              <select
                value={profile.data?.reading_level ?? "new"}
                onChange={(e) => setLevel.mutate(e.target.value as keyof typeof LEVELS)}
              >
                {Object.entries(LEVELS).map(([v, label]) => (
                  <option key={v} value={v}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {error && <p className="error banner">{error}</p>}
          <ThreadCanvas
            paperId={id}
            anchor={activeAnchor}
            pending={pending}
            nodes={nodes.filter((n) => n.anchor_id === activeAnchorId)}
            streaming={streaming}
            busy={busy}
            onAsk={ask}
            onAskPending={askPending}
            onCancelPending={() => setPending(null)}
            onRegenerate={(nodeId) => runStream(`/qa/${nodeId}/regenerate`, undefined)}
            onDeleteNode={(nodeId) => deleteNode.mutate(nodeId)}
            onDeleteAnchor={(anchorId) => deleteAnchor.mutate(anchorId)}
            onPage={(page) => pdfRef.current?.scrollToPage(page)}
            onOpenNode={setModalNode}
            view={view}
          />
        </section>
        {modalNode && (
          <AnswerModal
            nodeId={modalNode}
            nodes={nodes.filter((n) => n.anchor_id === activeAnchorId)}
            anchor={activeAnchor}
            streaming={streaming}
            busy={busy}
            onAsk={ask}
            onNavigate={setModalNode}
            onClose={() => setModalNode(null)}
            onPage={(page) => {
              setModalNode(null);
              pdfRef.current?.scrollToPage(page);
            }}
            onRegenerate={(nodeId) => runStream(`/qa/${nodeId}/regenerate`, undefined)}
          />
        )}
      </div>
    </div>
  );
}
