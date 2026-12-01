import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ACTIVE_STATUSES, api, type DiscoverItem, type DiscoverQuery, type DiscoverSettings } from "../lib/api";

const PAGE = 30;
const SOURCE_LABEL: Record<NonNullable<DiscoverQuery["source"]>, string> = {
  arxiv: "arXiv",
  openalex: "Research organisations",
  huggingface: "Hugging Face trending",
  feeds: "Company blogs & pages",
};

function ago(iso: string | null): string {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  const d = Math.round(s / 86400);
  return d < 31 ? `${d} d ago` : new Date(iso).toLocaleDateString();
}

export default function DiscoverPage() {
  const qc = useQueryClient();
  const [filters, setFilters] = useState<DiscoverQuery>({ sort: "recent", days: "30" });
  const [search, setSearch] = useState("");
  const [showSources, setShowSources] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const feed = useInfiniteQuery({
    queryKey: ["discover", filters],
    queryFn: ({ pageParam }) => api.discover({ ...filters, limit: String(PAGE), offset: String(pageParam) }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((n, p) => n + p.items.length, 0);
      return loaded < last.total ? loaded : undefined;
    },
    // While papers you added are being imported, refresh so "Open reader" appears when ready.
    refetchInterval: (q) =>
      q.state.data?.pages.some((p) => p.items.some((i) => i.paper_status && ACTIVE_STATUSES.includes(i.paper_status))) ? 4000 : false,
  });
  const first = feed.data?.pages[0];
  const items = feed.data?.pages.flatMap((p) => p.items) ?? [];

  // After "Refresh now", watch the status until the newest run finishes, then reload the list.
  const status = useQuery({ queryKey: ["discover-status"], queryFn: api.discoverStatus, refetchInterval: refreshing ? 4000 : false });
  const startedAt = useState(() => ({ t: 0 }))[0];
  useEffect(() => {
    if (!refreshing || !status.data) return;
    const latest = Math.max(0, ...status.data.map((r) => (r.finished_at ? new Date(r.finished_at).getTime() : 0)));
    if (latest > startedAt.t) {
      const timer = setTimeout(() => {
        setRefreshing(false);
        qc.invalidateQueries({ queryKey: ["discover"] });
      }, 6000); // let the remaining sources finish
      return () => clearTimeout(timer);
    }
    if (Date.now() - startedAt.t > 180_000) setRefreshing(false);
  }, [refreshing, status.data, startedAt, qc]);

  const refresh = useMutation({
    mutationFn: api.discoverRefresh,
    onSuccess: () => {
      startedAt.t = Date.now();
      setRefreshing(true);
    },
  });

  const set = (patch: Partial<DiscoverQuery>) => setFilters((f) => ({ ...f, ...patch }));
  const failed = status.data?.filter((r) => !r.ok) ?? [];

  return (
    <section className="discover">
      <div className="discover-head">
        <div>
          <h1>Discover</h1>
          <p className="muted">New data science and AI papers from arXiv, research labs and the community.</p>
        </div>
        <div className="discover-actions">
          <span className="muted small-text">
            {refreshing ? "Looking for new papers…" : first?.last_refresh ? `Updated ${ago(first.last_refresh)}` : "Not updated yet"}
          </span>
          <button type="button" className="secondary" onClick={() => refresh.mutate()} disabled={refreshing || refresh.isPending}>
            {refreshing ? "Refreshing…" : "Refresh now"}
          </button>
          <button type="button" className={showSources ? "" : "secondary"} onClick={() => setShowSources(!showSources)}>
            Sources
          </button>
        </div>
      </div>
      {refresh.isError && <p className="error">{(refresh.error as Error).message}</p>}
      {failed.length > 0 && !showSources && (
        <p className="hint">
          {failed.length} source{failed.length === 1 ? "" : "s"} could not be read last time ({failed.map((f) => f.source).join(", ")}).{" "}
          <button type="button" className="link inline" onClick={() => setShowSources(true)}>
            Details
          </button>
        </p>
      )}

      {showSources && <SourcesPanel onClose={() => setShowSources(false)} />}

      <div className="segmented-row">
        <div className="segmented" role="radiogroup" aria-label="Order">
          {(["recent", "trending"] as const).map((s) => (
            <button key={s} type="button" role="radio" aria-checked={filters.sort === s} className={filters.sort === s ? "on" : ""} onClick={() => set({ sort: s })}>
              {s === "recent" ? "Latest" : "Trending"}
            </button>
          ))}
        </div>
        <div className="org-chips" role="group" aria-label="Organisation">
          <button type="button" className={`chip ${!filters.org ? "on" : ""}`} onClick={() => set({ org: undefined })}>
            All
          </button>
          {first?.organisations.map((o) => (
            <button key={o} type="button" className={`chip ${filters.org === o ? "on" : ""}`} onClick={() => set({ org: filters.org === o ? undefined : o })}>
              {o}
            </button>
          ))}
        </div>
      </div>

      <form
        className="row filters"
        onSubmit={(e) => {
          e.preventDefault();
          set({ q: search.trim() || undefined });
        }}
      >
        <input
          className="grow"
          type="search"
          aria-label="Search new papers"
          placeholder="Search titles, abstracts and authors"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            if (!e.target.value) set({ q: undefined });
          }}
        />
        <select aria-label="Source" value={filters.source ?? ""} onChange={(e) => set({ source: (e.target.value || undefined) as DiscoverQuery["source"] })}>
          <option value="">All sources</option>
          {Object.entries(SOURCE_LABEL).map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
        <select aria-label="Type" value={filters.kind ?? ""} onChange={(e) => set({ kind: (e.target.value || undefined) as DiscoverQuery["kind"] })}>
          <option value="">Papers and posts</option>
          <option value="paper">Papers only</option>
          <option value="post">Blog posts only</option>
        </select>
        <select aria-label="Time" value={filters.days} onChange={(e) => set({ days: e.target.value })}>
          <option value="3">Last 3 days</option>
          <option value="7">Last week</option>
          <option value="30">Last month</option>
          <option value="90">Last 3 months</option>
        </select>
        <button type="submit">Search</button>
      </form>

      {feed.isLoading && <p className="muted">Loading…</p>}
      {feed.isError && <p className="error">{(feed.error as Error).message}</p>}
      {first && first.total === 0 && (
        <div className="empty small">
          {first.last_refresh ? (
            <p>No papers match these filters.</p>
          ) : (
            <>
              <h2>Nothing here yet</h2>
              <p>readIT checks for new papers every few hours. Click “Refresh now” to look right away.</p>
            </>
          )}
        </div>
      )}
      {first && first.total > 0 && (
        <p className="muted small-text">
          {first.total.toLocaleString()} {first.total === 1 ? "result" : "results"}
        </p>
      )}
      <ul className="discover-list">
        {items.map((item) => (
          <DiscoverCard key={item.id} item={item} onOrg={(o) => set({ org: o })} />
        ))}
      </ul>
      {feed.hasNextPage && (
        <div className="row center">
          <button type="button" className="secondary" onClick={() => feed.fetchNextPage()} disabled={feed.isFetchingNextPage}>
            {feed.isFetchingNextPage ? "Loading…" : "Show more"}
          </button>
        </div>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ card

function DiscoverCard({ item, onOrg }: { item: DiscoverItem; onOrg: (org: string) => void }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const add = useMutation({
    mutationFn: () => api.discoverImport(item.id),
    onSuccess: (r) => {
      setMessage(r.duplicate ? "Already in your library." : null);
      qc.invalidateQueries({ queryKey: ["discover"] });
      qc.invalidateQueries({ queryKey: ["papers"] });
    },
    onError: (e) => setMessage((e as Error).message),
  });
  const hide = useMutation({ mutationFn: () => api.discoverHide(item.id), onSuccess: () => qc.invalidateQueries({ queryKey: ["discover"] }) });

  const authors = item.authors.length > 3 ? `${item.authors.slice(0, 3).join(", ")} et al.` : item.authors.join(", ");
  const inLibrary = item.paper_id !== null;

  return (
    <li className="discover-card">
      <div className="discover-meta">
        {item.orgs.slice(0, 4).map((o) => (
          <button key={o} type="button" className="pill" onClick={() => onOrg(o)} title={`Show only ${o}`}>
            {o}
          </button>
        ))}
        <span className="muted small-text">{ago(item.published_at)}</span>
        {item.upvotes != null && (
          <span className="upvotes" title="Upvotes on Hugging Face">
            ▲ {item.upvotes}
          </span>
        )}
        {item.kind === "post" && <span className="kind-tag">Blog post</span>}
        <span className="grow" />
        <button type="button" className="icon-btn" title="Hide this" aria-label="Hide this item" onClick={() => hide.mutate()}>
          ×
        </button>
      </div>
      <h3>
        {item.url ? (
          <a href={item.url} target="_blank" rel="noreferrer noopener">
            {item.title}
          </a>
        ) : (
          item.title
        )}
      </h3>
      {authors && <p className="muted small-text">{authors}</p>}
      {item.abstract && (
        <p className={`abstract ${open ? "open" : ""}`}>
          {item.abstract}{" "}
        </p>
      )}
      <div className="discover-foot">
        {item.abstract && item.abstract.length > 260 && (
          <button type="button" className="link" onClick={() => setOpen(!open)}>
            {open ? "Show less" : "Show more"}
          </button>
        )}
        <span className="source-tags">{item.sources.join(" · ")}</span>
        <span className="grow" />
        {inLibrary ? (
          item.paper_status === "ready" ? (
            <Link className="open-link" to={`/paper/${item.paper_id}`}>
              In your library · Open reader →
            </Link>
          ) : item.paper_status === "failed" ? (
            <Link className="open-link" to="/">
              Import failed: see Library
            </Link>
          ) : (
            <span className="muted small-text">Adding to your library…</span>
          )
        ) : (
          <button type="button" onClick={() => add.mutate()} disabled={add.isPending} title={item.has_pdf ? "" : "readIT will look for the paper's PDF on this page"}>
            {add.isPending ? "Adding…" : item.has_pdf ? "+ Add to library" : "+ Find paper & add"}
          </button>
        )}
      </div>
      {message && <p className={add.isError ? "error small-text" : "muted small-text"}>{message}</p>}
    </li>
  );
}

// ------------------------------------------------------------------ sources panel

function SourcesPanel({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["discover-settings"], queryFn: api.discoverSettings });
  const status = useQuery({ queryKey: ["discover-status"], queryFn: api.discoverStatus });
  const [draft, setDraft] = useState<DiscoverSettings | null>(null);
  const [newOrg, setNewOrg] = useState({ name: "", ids: "" });
  const [newFeed, setNewFeed] = useState({ name: "", url: "", org: "" });
  useEffect(() => {
    if (settings.data && !draft) setDraft(structuredClone(settings.data));
  }, [settings.data, draft]);

  const save = useMutation({
    mutationFn: (s: DiscoverSettings) => api.saveDiscoverSettings(s),
    onSuccess: (s) => {
      qc.setQueryData(["discover-settings"], s);
      setDraft(structuredClone(s));
      qc.invalidateQueries({ queryKey: ["discover"] });
    },
  });

  if (!draft) return <div className="sources-panel">Loading sources…</div>;
  const update = (patch: Partial<DiscoverSettings>) => setDraft({ ...draft, ...patch });
  const runFor = (name: string) => status.data?.find((r) => r.source === name);

  const RunStatus = ({ name }: { name: string }) => {
    const r = runFor(name);
    if (!r) return <span className="muted small-text">not run yet</span>;
    return r.ok ? (
      <span className="ok small-text">
        ✓ {r.new} new · {ago(r.finished_at)}
      </span>
    ) : (
      <span className="error small-text" title={r.error ?? ""}>
        ✗ {r.error?.slice(0, 80)}
      </span>
    );
  };

  return (
    <div className="sources-panel">
      <div className="sources-head">
        <h2>Sources</h2>
        <button type="button" className="icon-btn close" onClick={onClose} aria-label="Close sources">
          ×
        </button>
      </div>
      <p className="muted small-text">
        readIT only collects titles, authors and abstracts. A paper's PDF is downloaded when you add it to your library. Websites'
        robots.txt rules are respected.
      </p>

      <div className="source-grid">
        <label className="switch">
          <input type="checkbox" checked={draft.sources.arxiv} onChange={(e) => update({ sources: { ...draft.sources, arxiv: e.target.checked } })} />
          <strong>arXiv</strong>
        </label>
        <RunStatus name="arXiv" />
        <label className="indent">
          Categories
          <input
            value={draft.arxiv_categories.join(", ")}
            onChange={(e) => update({ arxiv_categories: e.target.value.split(",").map((c) => c.trim()).filter(Boolean) })}
          />
        </label>

        <label className="switch">
          <input type="checkbox" checked={draft.sources.openalex} onChange={(e) => update({ sources: { ...draft.sources, openalex: e.target.checked } })} />
          <strong>Research organisations</strong> <span className="muted">(OpenAlex)</span>
        </label>
        <RunStatus name="OpenAlex" />
        <div className="indent">
          <div className="chips">
            {draft.organisations.map((o, i) => (
              <span key={o.name} className="tag" title={o.openalex_ids.join(", ")}>
                {o.name}
                <button type="button" className="tag-x" aria-label={`Remove ${o.name}`} onClick={() => update({ organisations: draft.organisations.filter((_, j) => j !== i) })}>
                  ×
                </button>
              </span>
            ))}
          </div>
          <div className="row">
            <input placeholder="Name, e.g. Amazon" value={newOrg.name} onChange={(e) => setNewOrg({ ...newOrg, name: e.target.value })} />
            <input
              className="grow"
              placeholder="OpenAlex institution IDs, e.g. I1311688040"
              value={newOrg.ids}
              onChange={(e) => setNewOrg({ ...newOrg, ids: e.target.value })}
            />
            <button
              type="button"
              className="secondary"
              disabled={!newOrg.name.trim() || !newOrg.ids.trim()}
              onClick={() => {
                update({
                  organisations: [
                    ...draft.organisations,
                    { name: newOrg.name.trim(), openalex_ids: newOrg.ids.split(/[\s,]+/).map((x) => x.trim().replace(/^.*\//, "")).filter(Boolean) },
                  ],
                });
                setNewOrg({ name: "", ids: "" });
              }}
            >
              Add
            </button>
          </div>
          <p className="muted small-text">
            Find an organisation's ID at{" "}
            <a href="https://openalex.org/institutions" target="_blank" rel="noreferrer noopener">
              openalex.org/institutions
            </a>
            .
          </p>
        </div>

        <label className="switch">
          <input type="checkbox" checked={draft.sources.huggingface} onChange={(e) => update({ sources: { ...draft.sources, huggingface: e.target.checked } })} />
          <strong>Hugging Face trending</strong>
        </label>
        <RunStatus name="Hugging Face" />

        <label className="switch">
          <input type="checkbox" checked={draft.sources.feeds} onChange={(e) => update({ sources: { ...draft.sources, feeds: e.target.checked } })} />
          <strong>Company blogs & research pages</strong>
        </label>
        <span />
        <div className="indent feeds">
          {draft.feeds.map((f, i) => (
            <div key={f.url} className="feed-row">
              <label className="switch">
                <input
                  type="checkbox"
                  checked={f.enabled}
                  onChange={(e) => update({ feeds: draft.feeds.map((x, j) => (j === i ? { ...x, enabled: e.target.checked } : x)) })}
                />
                {f.name}
              </label>
              <span className="muted small-text feed-url" title={f.url}>
                {f.kind === "page" ? "page · " : ""}
                {new URL(f.url).hostname}
              </span>
              <RunStatus name={f.name} />
              <button type="button" className="icon-btn" aria-label={`Remove ${f.name}`} onClick={() => update({ feeds: draft.feeds.filter((_, j) => j !== i) })}>
                ×
              </button>
            </div>
          ))}
          <div className="row">
            <input placeholder="Name" value={newFeed.name} onChange={(e) => setNewFeed({ ...newFeed, name: e.target.value })} />
            <input className="grow" placeholder="RSS or Atom feed address (https://…)" value={newFeed.url} onChange={(e) => setNewFeed({ ...newFeed, url: e.target.value })} />
            <input placeholder="Organisation (optional)" value={newFeed.org} onChange={(e) => setNewFeed({ ...newFeed, org: e.target.value })} />
            <button
              type="button"
              className="secondary"
              disabled={!newFeed.name.trim() || !/^https?:\/\//.test(newFeed.url.trim())}
              onClick={() => {
                update({
                  feeds: [...draft.feeds, { name: newFeed.name.trim(), url: newFeed.url.trim(), org: newFeed.org.trim() || null, kind: "rss", link_pattern: null, enabled: true }],
                });
                setNewFeed({ name: "", url: "", org: "" });
              }}
            >
              Add feed
            </button>
          </div>
        </div>
      </div>

      <div className="row sources-foot">
        <label>
          Check every
          <select value={draft.refresh_hours} onChange={(e) => update({ refresh_hours: Number(e.target.value) })}>
            {[1, 3, 6, 12, 24].map((h) => (
              <option key={h} value={h}>
                {h} hour{h === 1 ? "" : "s"}
              </option>
            ))}
          </select>
        </label>
        <label>
          Keep items for
          <select value={draft.keep_days} onChange={(e) => update({ keep_days: Number(e.target.value) })}>
            {[14, 30, 45, 90, 180].map((d) => (
              <option key={d} value={d}>
                {d} days
              </option>
            ))}
          </select>
        </label>
        <span className="grow" />
        {save.isError && <span className="error small-text">{(save.error as Error).message}</span>}
        {save.isSuccess && !save.isPending && <span className="ok small-text">Saved</span>}
        <button type="button" className="ghost" onClick={() => settings.data && setDraft(structuredClone(settings.data))}>
          Undo changes
        </button>
        <button type="button" onClick={() => save.mutate(draft)} disabled={save.isPending}>
          Save sources
        </button>
      </div>
    </div>
  );
}
