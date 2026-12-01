import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ACTIVE_STATUSES,
  api,
  type Paper,
  type PaperQuery,
  type ProgressEvent,
  type ReadingStatus,
} from "../lib/api";
import { useImportProgress } from "../lib/progress";

const STEP_LABEL: Record<string, string> = {
  queued: "Waiting to start…",
  fetching: "Downloading…",
  parsing: "Reading the paper…",
  embedding: "Indexing for search…",
  checking: "Checking the topic…",
};

const READING: Record<ReadingStatus, string> = { to_read: "To read", reading: "Reading", done: "Done" };

export default function LibraryPage() {
  const [filters, setFilters] = useState<PaperQuery>({ sort: "recent" });
  const [search, setSearch] = useState("");
  const progress = useImportProgress();
  const papers = useQuery({
    queryKey: ["papers", filters],
    queryFn: () => api.papers(filters),
    // Safety net if live events are not arriving: poll while something is importing.
    refetchInterval: (q) => (q.state.data?.some((p) => ACTIVE_STATUSES.includes(p.status)) ? 5000 : false),
  });

  const total = papers.data?.length ?? 0;
  const filtering = Boolean(filters.q || filters.status || filters.reading_status || filters.tag);

  return (
    <section>
      <div className="page-head">
        <h1>Library</h1>
        <span className="muted">{total > 0 && `${total} paper${total === 1 ? "" : "s"}`}</span>
      </div>

      <AddPapers />

      <form
        className="row filters"
        onSubmit={(e) => {
          e.preventDefault();
          setFilters((f) => ({ ...f, q: search.trim() || undefined }));
        }}
      >
        <input
          className="grow"
          type="search"
          aria-label="Search papers"
          placeholder="Search titles, authors and full text"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            if (!e.target.value) setFilters((f) => ({ ...f, q: undefined }));
          }}
        />
        <select
          aria-label="Import status"
          value={filters.status ?? ""}
          onChange={(e) => setFilters((f) => ({ ...f, status: e.target.value || undefined }))}
        >
          <option value="">All papers</option>
          <option value="ready">Ready</option>
          <option value="active">Importing</option>
          <option value="failed">Failed</option>
        </select>
        <select
          aria-label="Reading status"
          value={filters.reading_status ?? ""}
          onChange={(e) => setFilters((f) => ({ ...f, reading_status: e.target.value || undefined }))}
        >
          <option value="">Any reading status</option>
          {Object.entries(READING).map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
        <select
          aria-label="Sort"
          value={filters.sort}
          onChange={(e) => setFilters((f) => ({ ...f, sort: e.target.value as PaperQuery["sort"] }))}
        >
          <option value="recent">Recently added</option>
          <option value="title">Title</option>
          <option value="year">Year</option>
        </select>
        <button type="submit">Search</button>
      </form>
      {filters.tag && (
        <p>
          Tag: <span className="tag">{filters.tag}</span>{" "}
          <button type="button" className="link" onClick={() => setFilters((f) => ({ ...f, tag: undefined }))}>
            Clear
          </button>
        </p>
      )}

      {papers.isLoading && <p className="muted">Loading your library…</p>}
      {papers.isError && <p className="error">{(papers.error as Error).message}</p>}
      {papers.data && papers.data.length === 0 && (
        <div className="empty small">
          {filtering ? (
            <p>No papers match these filters.</p>
          ) : (
            <>
              <h2>Your library is empty</h2>
              <p>Drop a PDF above, or paste an arXiv ID such as 1706.03762 to import “Attention Is All You Need”.</p>
            </>
          )}
        </div>
      )}
      <ul className="papers">
        {papers.data?.map((p) => (
          <PaperCard
            key={p.id}
            paper={p}
            live={progress[p.id]}
            onTag={(tag) => setFilters((f) => ({ ...f, tag }))}
          />
        ))}
      </ul>
    </section>
  );
}

// ------------------------------------------------------------------ add papers

function AddPapers() {
  const qc = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [source, setSource] = useState("");
  const [messages, setMessages] = useState<{ ok: boolean; text: string }[]>([]);

  const upload = useMutation({
    mutationFn: api.upload,
    onSuccess: (results) => {
      setMessages(
        results.map((r) =>
          r.error
            ? { ok: false, text: `${r.filename}: ${r.error}` }
            : r.duplicate
              ? { ok: true, text: `${r.filename} is already in your library.` }
              : { ok: true, text: `${r.filename} added. Importing…` },
        ),
      );
      qc.invalidateQueries({ queryKey: ["papers"] });
    },
    onError: (e) => setMessages([{ ok: false, text: (e as Error).message }]),
  });

  const importIt = useMutation({
    mutationFn: api.importPaper,
    onSuccess: (r) => {
      setSource("");
      setMessages([
        r.duplicate
          ? { ok: true, text: `“${r.paper.title ?? "This paper"}” is already in your library.` }
          : { ok: true, text: "Import started. The paper will appear below." },
      ]);
      qc.invalidateQueries({ queryKey: ["papers"] });
    },
    onError: (e) => setMessages([{ ok: false, text: (e as Error).message }]),
  });

  const addFiles = (list: FileList | null) => {
    const files = Array.from(list ?? []).filter((f) => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf"));
    if (files.length) upload.mutate(files);
    else if (list?.length) setMessages([{ ok: false, text: "Only PDF files can be added." }]);
  };

  return (
    <div className="add-papers">
      <div
        className={`dropzone ${dragging ? "dragging" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          addFiles(e.dataTransfer.files);
        }}
      >
        <p>
          <strong>Drop PDFs here</strong> or{" "}
          <button type="button" className="link inline" onClick={() => inputRef.current?.click()}>
            choose files
          </button>
        </p>
        <p className="muted small-text">Up to 50 MB each. Data science and machine learning papers work best.</p>
        <input
          ref={inputRef}
          type="file"
          accept="application/pdf,.pdf"
          multiple
          hidden
          onChange={(e) => {
            addFiles(e.target.files);
            e.target.value = "";
          }}
        />
        {upload.isPending && <p className="muted">Uploading…</p>}
      </div>
      <form
        className="row import"
        onSubmit={(e) => {
          e.preventDefault();
          if (source.trim()) importIt.mutate(source.trim());
        }}
      >
        <label className="grow">
          <strong className="import-title">Import from arXiv, a DOI or a link</strong>
          <input
            placeholder="e.g. 1706.03762, https://arxiv.org/abs/2106.09685 or 10.1145/…"
            value={source}
            onChange={(e) => setSource(e.target.value)}
          />
        </label>
        <button type="submit" disabled={!source.trim() || importIt.isPending}>
          {importIt.isPending ? "Adding…" : "Import"}
        </button>
      </form>
      {messages.length > 0 && (
        <ul className="messages" aria-live="polite">
          {messages.map((m, i) => (
            <li key={i} className={m.ok ? "ok" : "error"}>
              {m.text}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ paper card

function authorsLine(authors: string[]): string {
  if (authors.length <= 3) return authors.join(", ");
  return `${authors.slice(0, 3).join(", ")} et al.`;
}

function PaperCard({ paper: p, live, onTag }: { paper: Paper; live?: ProgressEvent; onTag: (tag: string) => void }) {
  const qc = useQueryClient();
  const status = live && live.status !== p.status && ACTIVE_STATUSES.includes(p.status) ? live.status : p.status;
  const active = ACTIVE_STATUSES.includes(status);
  const pct = live?.pct ?? (status === "queued" ? 2 : 10);
  const refresh = () => qc.invalidateQueries({ queryKey: ["papers"] });

  const update = useMutation({ mutationFn: (body: Parameters<typeof api.updatePaper>[1]) => api.updatePaper(p.id, body), onSuccess: refresh });
  const retry = useMutation({ mutationFn: () => api.retryPaper(p.id), onSuccess: refresh });
  const remove = useMutation({ mutationFn: () => api.deletePaper(p.id), onSuccess: refresh });
  const [tagDraft, setTagDraft] = useState("");

  const title = p.title ?? (p.arxiv_id ? `arXiv ${p.arxiv_id}` : "Untitled paper");
  const meta = [p.year, p.venue, p.page_count ? `${p.page_count} pages` : null].filter(Boolean).join(" · ");

  return (
    <li className={`paper ${status}`}>
      <div className="paper-main">
        <h3>{status === "ready" ? <Link to={`/paper/${p.id}`}>{title}</Link> : title}</h3>
        {p.authors.length > 0 && <p className="muted">{authorsLine(p.authors)}</p>}
        {(meta || p.question_count > 0) && (
          <p className="muted small-text">
            {meta}
            {p.question_count > 0 && (
              <>
                {meta && " · "}
                <span className="pill">
                  {p.question_count} question{p.question_count === 1 ? "" : "s"}
                </span>
              </>
            )}
          </p>
        )}

        {active && (
          <div className="progress" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
            <div className="bar" style={{ width: `${pct}%` }} />
            <span>{STEP_LABEL[status] ?? "Working…"}</span>
          </div>
        )}
        {status === "failed" && (
          <p className="error">
            {p.error ?? "Import failed."}{" "}
            <button type="button" className="link" onClick={() => retry.mutate()} disabled={retry.isPending}>
              Try again
            </button>
          </p>
        )}
        {status === "ready" && p.in_scope === false && (
          <p className="hint">Outside our data science focus, so explanations may be weaker. {p.domain_reason}</p>
        )}
        {status === "ready" && p.warnings.map((w) => <p key={w} className="hint">{w}</p>)}

        <div className="tags">
          {p.tags.map((t) => (
            <span key={t} className="tag">
              <button type="button" className="link inline" onClick={() => onTag(t)}>
                {t}
              </button>
              <button
                type="button"
                className="tag-x"
                aria-label={`Remove tag ${t}`}
                onClick={() => update.mutate({ tags: p.tags.filter((x) => x !== t) })}
              >
                ×
              </button>
            </span>
          ))}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const t = tagDraft.trim();
              if (t) update.mutate({ tags: [...p.tags, t] });
              setTagDraft("");
            }}
          >
            <input
              className="tag-input"
              aria-label="Add a tag"
              placeholder="+ tag"
              maxLength={40}
              value={tagDraft}
              onChange={(e) => setTagDraft(e.target.value)}
            />
          </form>
        </div>
      </div>

      <div className="paper-side">
        {status === "ready" && (
          <Link className="open-link" to={`/paper/${p.id}`}>
            Open reader →
          </Link>
        )}
        <select
          aria-label="Reading status"
          value={p.reading_status}
          onChange={(e) => update.mutate({ reading_status: e.target.value as ReadingStatus })}
        >
          {Object.entries(READING).map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="link danger"
          onClick={() => {
            if (window.confirm(`Delete “${title}” and its PDF from your library?`)) remove.mutate();
          }}
        >
          Delete
        </button>
      </div>
    </li>
  );
}
