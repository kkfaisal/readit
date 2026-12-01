// Small typed client for the readIT API. Types mirror backend/readit/api/*.py.

export type CheckStatus = "ok" | "down" | "skipped";
export interface Health {
  status: "ok" | "degraded";
  version: string;
  mode: string;
  offline_mode: boolean;
  checks: Record<string, { status: CheckStatus; detail: string | null }>;
}

export interface Provider {
  name: string;
  label: string;
  is_local: boolean;
  needs_key: boolean;
  supports_embeddings: boolean;
  enabled: boolean;
  has_key: boolean;
  key_masked: string | null;
  key_source: "settings" | "env" | null;
  base_url: string;
  docs_url: string;
}

export interface TestResult {
  ok: boolean;
  message: string;
  code: string | null;
  models: string[];
}

export type TaskName = "popover" | "explain" | "chat" | "paper_card" | "vision" | "embed";
export interface TaskModel {
  task: TaskName;
  provider: string;
  model: string;
  fallback_to_local: boolean;
  is_default: boolean;
}

export interface TryResult {
  ok: boolean;
  provider: string | null;
  model: string | null;
  used_fallback: boolean;
  reply: string | null;
  code: string | null;
  message: string | null;
}

export interface Usage {
  since: string;
  total_cost_usd: number;
  monthly_limit_usd: number | null;
  rows: { provider: string; model: string; calls: number; input_tokens: number; output_tokens: number; cost_usd: number }[];
}

export type PaperStatus = "queued" | "fetching" | "parsing" | "embedding" | "checking" | "ready" | "failed";
export type ReadingStatus = "to_read" | "reading" | "done";
export const ACTIVE_STATUSES: PaperStatus[] = ["queued", "fetching", "parsing", "embedding", "checking"];

export interface Paper {
  id: string;
  title: string | null;
  authors: string[];
  abstract: string | null;
  year: number | null;
  venue: string | null;
  doi: string | null;
  arxiv_id: string | null;
  source: "upload" | "arxiv" | "doi" | "url";
  status: PaperStatus;
  error: string | null;
  warnings: string[];
  page_count: number | null;
  parser: string | null;
  in_scope: boolean | null;
  domain_reason: string | null;
  local_only: boolean;
  reading_status: ReadingStatus;
  tags: string[];
  question_count: number;
  created_at: string;
  updated_at: string;
}

export interface UploadResult {
  filename: string;
  paper: Paper | null;
  duplicate: boolean;
  error: string | null;
}

export interface Structure {
  paper_id: string;
  parser: string | null;
  sections: {
    id: string;
    heading: string;
    level: number;
    page_start: number | null;
    page_end: number | null;
    chunks: { id: string; ordinal: number; kind: string; text: string; page: number | null }[];
  }[];
}

export interface PaperQuery {
  q?: string;
  status?: string;
  reading_status?: string;
  tag?: string;
  sort?: "recent" | "title" | "year";
}

export interface ProgressEvent {
  type: "paper";
  paper_id: string;
  status: PaperStatus;
  pct: number;
  title: string | null;
  error?: string;
}

export interface Anchor {
  id: string;
  kind: "text" | "area";
  page: number;
  rects: number[][]; // [x, y, w, h] as fractions of the page
  quote: string | null;
  has_image: boolean;
  created_at: string;
}

export interface QANode {
  id: string;
  anchor_id: string;
  parent_id: string | null;
  relation: "root" | "followup" | "branch";
  question: string;
  answer: string;
  status: "answering" | "done" | "error";
  error: string | null;
  pages: number[];
  provider: string | null;
  model: string | null;
  created_at: string;
}

export interface Threads {
  anchors: Anchor[];
  nodes: QANode[];
}

export interface NewAnchor {
  kind: "text" | "area";
  page: number;
  rects: number[][];
  quote?: string | null;
  image?: string | null;
}

export interface AskBody {
  question: string;
  anchor_id?: string;
  parent_id?: string;
  relation: "root" | "followup" | "branch";
}

export type AskEvent =
  | { event: "node"; data: QANode }
  | { event: "delta"; data: { text: string } }
  | { event: "error"; data: { code: string; message: string } }
  | { event: "done"; data: QANode };

/** POST and read Server-Sent Events from the response body. */
export async function streamSSE(path: string, body: unknown, onEvent: (e: AskEvent) => void): Promise<void> {
  const resp = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!resp.ok || !resp.body) {
    let message = `Request failed (${resp.status})`;
    try {
      const err = await resp.json();
      if (typeof err.detail === "string") message = err.detail;
    } catch {
      /* keep default */
    }
    throw new ApiError(resp.status, message);
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index;
    while ((index = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, index);
      buffer = buffer.slice(index + 2);
      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (data) onEvent({ event, data: JSON.parse(data) } as AskEvent);
    }
  }
}

export interface DiscoverItem {
  id: string;
  kind: "paper" | "post";
  title: string;
  authors: string[];
  orgs: string[];
  abstract: string | null;
  arxiv_id: string | null;
  url: string | null;
  has_pdf: boolean;
  sources: string[];
  categories: string[];
  upvotes: number | null;
  published_at: string | null;
  paper_id: string | null;
  paper_status: PaperStatus | null;
}

export interface DiscoverList {
  items: DiscoverItem[];
  total: number;
  last_refresh: string | null;
  organisations: string[];
}

export interface DiscoverQuery {
  q?: string;
  org?: string;
  source?: "arxiv" | "openalex" | "huggingface" | "feeds";
  kind?: "paper" | "post";
  days?: string;
  sort?: "recent" | "trending";
  limit?: string;
  offset?: string;
}

export interface DiscoverRun {
  source: string;
  ok: boolean;
  found: number;
  new: number;
  error: string | null;
  finished_at: string | null;
}

export interface DiscoverFeed {
  name: string;
  org: string | null;
  url: string;
  kind: "rss" | "page";
  link_pattern: string | null;
  enabled: boolean;
}

export interface DiscoverSettings {
  sources: { arxiv: boolean; openalex: boolean; huggingface: boolean; feeds: boolean };
  arxiv_categories: string[];
  arxiv_max_results: number;
  organisations: { name: string; openalex_ids: string[] }[];
  feeds: DiscoverFeed[];
  days_back: number;
  keep_days: number;
  refresh_hours: number;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const isForm = init?.body instanceof FormData; // the browser sets the multipart boundary
  const resp = await fetch(`/api${path}`, {
    ...init,
    headers: isForm ? init?.headers : { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!resp.ok) {
    let message = `Request failed (${resp.status})`;
    try {
      const body = await resp.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      /* keep default message */
    }
    throw new ApiError(resp.status, message);
  }
  if (resp.status === 204) return undefined as T;
  return resp.json() as Promise<T>;
}

const json = (body: unknown) => JSON.stringify(body);

function query(params: Record<string, string | undefined>): string {
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== "") as [string, string][];
  return entries.length ? `?${new URLSearchParams(entries)}` : "";
}

export const api = {
  discover: (params: DiscoverQuery) => request<DiscoverList>(`/discover${query({ ...params })}`),
  discoverImport: (id: string) => request<{ paper: Paper; duplicate: boolean }>(`/discover/${id}/import`, { method: "POST" }),
  discoverHide: (id: string) => request<void>(`/discover/${id}/hide`, { method: "POST" }),
  discoverRefresh: () => request<{ status: string }>("/discover/refresh", { method: "POST" }),
  discoverStatus: () => request<DiscoverRun[]>("/discover/status"),
  discoverSettings: () => request<DiscoverSettings>("/discover/settings"),
  saveDiscoverSettings: (body: DiscoverSettings) =>
    request<DiscoverSettings>("/discover/settings", { method: "PUT", body: json(body) }),
  threads: (paperId: string) => request<Threads>(`/papers/${paperId}/threads`),
  createAnchor: (paperId: string, body: NewAnchor) =>
    request<Anchor>(`/papers/${paperId}/anchors`, { method: "POST", body: json(body) }),
  deleteAnchor: (id: string) => request<void>(`/anchors/${id}`, { method: "DELETE" }),
  deleteNode: (id: string) => request<void>(`/qa/${id}`, { method: "DELETE" }),
  profile: () => request<{ reading_level: "new" | "business" | "technical" }>("/profile"),
  setReadingLevel: (reading_level: "new" | "business" | "technical") =>
    request<{ reading_level: string }>("/profile", { method: "PATCH", body: json({ reading_level }) }),
  papers: (params: PaperQuery = {}) => request<Paper[]>(`/papers${query({ ...params })}`),
  paper: (id: string) => request<Paper>(`/papers/${id}`),
  structure: (id: string) => request<Structure>(`/papers/${id}/structure`),
  upload: (files: File[]) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    return request<UploadResult[]>("/papers", { method: "POST", body: form });
  },
  importPaper: (source: string) =>
    request<{ paper: Paper; duplicate: boolean }>("/papers/import", { method: "POST", body: json({ source }) }),
  updatePaper: (id: string, body: Partial<Pick<Paper, "title" | "tags" | "reading_status" | "local_only">>) =>
    request<Paper>(`/papers/${id}`, { method: "PATCH", body: json(body) }),
  retryPaper: (id: string) => request<Paper>(`/papers/${id}/retry`, { method: "POST" }),
  deletePaper: (id: string) => request<void>(`/papers/${id}`, { method: "DELETE" }),
  health: () => request<Health>("/health"),
  providers: () => request<Provider[]>("/settings/providers"),
  updateProvider: (name: string, body: { api_key?: string; clear_key?: boolean; base_url?: string; enabled?: boolean }) =>
    request<Provider>(`/settings/providers/${name}`, { method: "PUT", body: json(body) }),
  testProvider: (name: string) => request<TestResult>(`/settings/providers/${name}/test`, { method: "POST" }),
  models: (name: string) => request<string[]>(`/settings/providers/${name}/models`),
  tasks: () => request<TaskModel[]>("/settings/tasks"),
  updateTasks: (items: Omit<TaskModel, "is_default">[]) =>
    request<TaskModel[]>("/settings/tasks", { method: "PUT", body: json(items) }),
  resetTask: (task: TaskName) => request<TaskModel[]>(`/settings/tasks/${task}`, { method: "DELETE" }),
  tryTask: (task: TaskName) => request<TryResult>(`/settings/tasks/${task}/test`, { method: "POST" }),
  usage: () => request<Usage>("/settings/usage"),
  setBudget: (monthly_limit_usd: number | null) =>
    request<{ monthly_limit_usd: number | null }>("/settings/budget", { method: "PUT", body: json({ monthly_limit_usd }) }),
};
