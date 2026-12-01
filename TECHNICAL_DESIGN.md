# readIT — Technical Design Document (v0.1)

| | |
|---|---|
| **Status** | Draft for review |
| **Date** | 2026-11-30 |
| **Implements** | [REQUIREMENTS.md](REQUIREMENTS.md) v0.2 (requirement IDs such as `KG-6` refer to it) |
| **Licence** | Apache-2.0 |

---

## 1. Summary

readIT is a local, self-hosted web app started with `docker compose up`. It has:
- a **React** single-page app served by **nginx**;
- a **FastAPI** (Python 3.12) API that streams AI output to the browser with Server-Sent Events (SSE);
- a **Celery** worker for slow jobs (parsing, embedding, Paper Card);
- **PostgreSQL 16 + pgvector** as the only database (data, vectors, full-text search);
- **Redis** for the job queue, progress events and short-lived cache;
- **GROBID** for scientific PDF structure;
- **Ollama** for local models, plus **OpenAI, Anthropic and DeepSeek** through **LiteLLM**.

Design rules:
1. **One database.** No separate vector or graph database; the deep-dive tree is a table with `parent_id`.
2. **Provider-neutral AI.** All AI calls go through one `LLMRouter`; prompts never depend on one provider.
3. **Grounded by construction.** Every explanation is built from retrieved paper chunks and must cite them.
4. **Slow work in the background, fast work streamed.** The Paper Card and glossary are made at import time; interactive calls are small and stream.
5. **Permissive licences only in the default images** (Apache-2.0, MIT, BSD, MPL-2.0).

---

## 2. Repository Layout

```
readIT/
├── LICENSE  NOTICE  README.md  CONTRIBUTING.md  CODE_OF_CONDUCT.md  SECURITY.md  CHANGELOG.md
├── .env.example
├── docker-compose.yml              # default stack
├── docker-compose.gpu.yml          # override: NVIDIA GPU for Ollama
├── docker-compose.dev.yml          # override: hot reload, exposed ports
├── backend/
│   ├── pyproject.toml              # uv-managed; ruff, mypy, pytest config
│   ├── Dockerfile                  # one image, two roles: api and worker
│   ├── alembic/                    # database migrations
│   └── readit/
│       ├── main.py                 # FastAPI app factory
│       ├── config.py               # pydantic-settings (reads .env)
│       ├── db/                     # SQLAlchemy models, session, repositories
│       ├── api/                    # routers: papers, reader, dive, notes, chat, settings, jobs, profiles
│       ├── services/               # business logic (no HTTP, no SQL strings)
│       │   ├── ingest/             # import, parse, chunk, embed, domain check
│       │   ├── understand/         # paper card, explain, popover, glossary
│       │   ├── dive/               # go-deeper, reuse detection, map
│       │   ├── retrieval/          # hybrid search
│       │   └── notes/
│       ├── llm/
│       │   ├── router.py           # LLMRouter: task → provider/model
│       │   ├── providers.py        # provider registry (Ollama, OpenAI, Anthropic, DeepSeek)
│       │   ├── structured.py       # JSON-schema output + validation + retry
│       │   ├── citations.py        # citation parsing and checking
│       │   ├── usage.py            # token/cost metering, budget
│       │   └── prompts/            # Jinja2 templates, versioned (*.j2)
│       ├── parsers/                # PDF parser plugins (grobid, pdfium, pdfplumber, ocr, marker*)
│       ├── worker/                 # Celery app and tasks
│       ├── security/               # key encryption, auth, upload checks
│       └── events.py               # Redis pub/sub → SSE
│   └── tests/                      # unit, integration (testcontainers), golden prompt tests
├── frontend/
│   ├── package.json  vite.config.ts  Dockerfile (build → nginx)
│   └── src/
│       ├── app/                    # routes, layout
│       ├── features/               # library, reader, paper-card, dive, notes, chat, settings
│       ├── components/             # shared UI
│       ├── lib/                    # api client (generated from OpenAPI), sse, history
│       └── styles/
├── eval/                           # eval set (open-access papers + questions) and runner
├── docs/                           # MkDocs Material site
└── .github/workflows/              # ci.yml, release.yml, licence.yml, docs.yml
```

`*` Marker and PyMuPDF parsers are **optional add-ons** (`pip install readit-parser-marker`), not part of the default image.

---

## 3. Runtime Topology

### 3.1 Services

| Service | Image | Role | Port (host) |
|---|---|---|---|
| `web` | `ghcr.io/<org>/readit-web` (nginx + built SPA) | Serves UI, proxies `/api` to `api` | `127.0.0.1:8080` |
| `api` | `ghcr.io/<org>/readit-backend` | FastAPI (uvicorn) | internal `8000` |
| `worker` | same backend image, `celery worker` command | Ingestion, Paper Card, re-index | none |
| `postgres` | `pgvector/pgvector:pg16` | Data, vectors, FTS | none |
| `redis` | `redis:7-alpine` | Queue, pub/sub, cache | none |
| `grobid` | `grobid/grobid` (lightweight, CRF-only image) | PDF structure | none |
| `ollama` | `ollama/ollama` | Local models (profile `ollama`) | none |

### 3.2 `docker-compose.yml` (sketch)

```yaml
name: readit

x-backend: &backend
  image: ghcr.io/${READIT_ORG:-readit}/readit-backend:${READIT_VERSION:-latest}
  env_file: .env
  depends_on:
    postgres: { condition: service_healthy }
    redis:    { condition: service_started }
  volumes:
    - pdfs:/data/pdfs
  restart: unless-stopped

services:
  web:
    image: ghcr.io/${READIT_ORG:-readit}/readit-web:${READIT_VERSION:-latest}
    ports: ["${READIT_BIND:-127.0.0.1}:${READIT_PORT:-8080}:80"]
    depends_on: [api]
    restart: unless-stopped

  api:
    <<: *backend
    command: ["readit", "serve"]          # runs alembic upgrade head, then uvicorn
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/api/health"]

  worker:
    <<: *backend
    command: ["readit", "worker"]         # celery -A readit.worker worker -c ${WORKER_CONCURRENCY:-2}

  postgres:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_DB: readit
      POSTGRES_USER: readit
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    volumes: [pgdata:/var/lib/postgresql/data]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U readit"]

  redis:
    image: redis:7-alpine

  grobid:
    image: grobid/grobid:${GROBID_VERSION}
    profiles: ["full"]                    # skipped in "lite" mode

  ollama:
    image: ollama/ollama
    volumes: [models:/root/.ollama]
    profiles: ["ollama"]                  # off on macOS (run Ollama natively instead)

volumes: { pdfs: {}, pgdata: {}, models: {} }
```

Start-up commands, by machine type:

| Machine | Command |
|---|---|
| Linux / Windows (CPU) | `docker compose --profile full --profile ollama up -d` |
| Linux with NVIDIA GPU | add `-f docker-compose.gpu.yml` |
| macOS (Apple Silicon) | install Ollama natively; `OLLAMA_BASE_URL=http://host.docker.internal:11434`; `docker compose --profile full up -d` |
| Small machine ("lite") | omit `--profile full` (no GROBID; pypdfium2 + pdfplumber only) |
| Cloud models only | omit `--profile ollama`; embeddings via OpenAI |

A `Makefile` / `readit` helper script hides these flags (`make up`, `make up-gpu`, `make up-mac`). On first start, the API pulls the default Ollama models if they are missing and shows progress in the UI.

### 3.3 Request flow (go deeper)

```
Browser ──POST /api/dive/nodes (stream)──▶ api
  api: load parent node + breadcrumb ─▶ reuse check (KG-6) ──hit──▶ return existing node
                                                  │ miss
  api: hybrid retrieval (pgvector + FTS) ─▶ prompt ─▶ LLMRouter ─▶ LiteLLM ─▶ provider
  ◀── SSE: token… token… terms… citations… done (node saved) ──
```

---

## 3a. Reader and Question Trees (core feature, implemented)

**Screen:** `/paper/:id` is split: PDF on the left (react-pdf / PDF.js, text layer for selection), question
canvas on the right. `?q=<anchor id>` in the URL keeps the open tree.

**Data:**
- `anchor`: one selection: `kind` (`text` | `area`), `page`, `rects` as page fractions `[x, y, w, h]`
  (zoom-independent), `quote` (selected text, or text found inside the area), `image_path` (PNG crop of an area).
- `qa_node`: one question + answer: `anchor_id`, `parent_id`, `relation` (`root` | `followup` | `branch`),
  `question`, `answer`, `status` (`answering` | `done` | `error`), `pages` cited, `provider`, `model`.
  Deleting a node cascades to everything asked from it.

**Canvas layout:** a column starts at a `root` or `branch` node and continues through its `followup` child
chain. A node's other children (`branch`) render as columns to the right of that node's row. Pure CSS flex,
no graph library.

**Answering** (`POST /api/papers/{id}/ask`, Server-Sent Events `node → delta… → done`):
1. Path = ancestors of the parent node up to the root (both follow-ups and branches).
2. Retrieval = cosine similarity between the question (+ last answer + selection) embedding and the paper's
   chunk embeddings, plus up to two chunks from the selection's page.
3. Messages = system (reading level, cite pages, excerpts are data) → first user turn (title, abstract,
   excerpts, selection, image if any, first question) → earlier Q/A pairs → the new question (prefixed
   "About your previous answer…" for a branch).
4. Text selections use the `explain` task model; area selections use the new **`vision`** task model
   (DeepSeek has no vision; e.g. OpenAI `gpt-4.1-mini`).
5. Cited pages "(p. N)" are parsed from the answer and stored.

**API:** `POST /papers/{id}/anchors`, `GET /papers/{id}/threads`, `POST /papers/{id}/ask`,
`POST /qa/{id}/regenerate`, `DELETE /qa/{id}`, `DELETE /anchors/{id}`, `GET /anchors/{id}/image`.

**GROBID** is now **opt-in** (`--profile grobid`, `GROBID_ENABLED=true`): on an 8 GB Docker VM shared with
other stacks it was repeatedly OOM-killed. The pypdfium2 parser is the default.

## 3b. Discover Feed (implemented)

**Sources** (`services/discover/sources.py`), each with an offline-tested parser:
| Source | How | Notes |
|---|---|---|
| arXiv | `export.arxiv.org/api/query`, newest in `cs.LG, cs.AI, cs.CL, cs.CV, stat.ML` | One request per refresh; arXiv asks for ≥3 s between requests |
| OpenAlex | `/works` filtered by `authorships.institutions.lineage` (followed organisations), `primary_topic.field.id:17` (computer science), last `days_back` days | Up to 3 pages; optional `OPENALEX_API_KEY`; orgs matched via institution lineage |
| Hugging Face | `/api/daily_papers` | Gives arXiv IDs and upvotes ("Trending") |
| Feeds / pages | RSS/Atom feeds; or a research listing page + article pages (Anthropic has no feed) | `robots.txt` checked first; at most 12 new article pages per refresh; same-site links only |

**Storage:** `discovered_item` (one row per paper, merged by arXiv ID → DOI → URL; sources, orgs and
categories are unioned; upvotes take the max), `discovery_run` (per-source result), `app_setting`
("discovery" JSON: sources on/off, categories, organisations with OpenAlex IDs, feeds, intervals).
Items older than `keep_days` (default 45) are pruned. Future publication dates are capped at "now".

**Scheduling:** the worker runs Celery beat (`-B`); an hourly tick refreshes when `refresh_hours`
(default 6) has passed. "Refresh now" forces it. A Redis lock prevents overlapping refreshes. One
failing source never stops the others.

**Add to library:** arXiv items import by arXiv ID; others by PDF link; blog posts are fetched once
(after a robots.txt check) to find an arXiv or PDF link, otherwise the user is told to open the post.
Imports reuse `create_import()` (same duplicate checks as the import box) and carry the real title.

## 4. Data Model (PostgreSQL)

All tables have `created_at`/`updated_at`. IDs are UUIDv7 (sortable). Every user-owned row carries `profile_id`, and every query filters by it.

```sql
-- Profiles (ACC-1, ACC-3). Single-user mode = one row, no password.
CREATE TABLE profile (
  id uuid PRIMARY KEY,
  name text NOT NULL,
  password_hash text,                       -- argon2id; NULL in single-user mode
  reading_level text NOT NULL DEFAULT 'new',-- new | business | technical (UND-2)
  interests text[] NOT NULL DEFAULT '{}'
);

-- Papers and files
CREATE TABLE paper (
  id uuid PRIMARY KEY,
  profile_id uuid NOT NULL REFERENCES profile ON DELETE CASCADE,
  title text, authors jsonb, abstract text, year int, venue text,
  doi text, arxiv_id text, sha256 text NOT NULL,   -- duplicate check (ING-6)
  pdf_path text NOT NULL,
  status text NOT NULL,                     -- queued|parsing|embedding|summarizing|ready|failed
  domain_score real, in_scope boolean,      -- ING-9
  local_only boolean NOT NULL DEFAULT false,-- LLM-6 lock
  reading_status text NOT NULL DEFAULT 'to_read',
  progress jsonb,                           -- last page/section (RD-3)
  tags text[] NOT NULL DEFAULT '{}',
  UNIQUE (profile_id, sha256)
);

CREATE TABLE section (
  id uuid PRIMARY KEY, paper_id uuid REFERENCES paper ON DELETE CASCADE,
  ordinal int, heading text, level int, page_start int, page_end int
);

CREATE TABLE chunk (
  id uuid PRIMARY KEY, paper_id uuid REFERENCES paper ON DELETE CASCADE,
  section_id uuid REFERENCES section, ordinal int,
  kind text,                                -- text | equation | figure_caption | table
  text text NOT NULL,
  page int, bbox jsonb,                     -- for scrolling/highlighting the cited passage (UND-8)
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);
CREATE INDEX chunk_tsv ON chunk USING gin (tsv);

-- Embeddings: one row per chunk per embedding model, so switching model can
-- re-index in the background without downtime.
CREATE TABLE embedding_model (
  id smallserial PRIMARY KEY, provider text, model text, dim int,
  active boolean NOT NULL DEFAULT false
);
CREATE TABLE chunk_embedding (
  chunk_id uuid REFERENCES chunk ON DELETE CASCADE,
  model_id smallint REFERENCES embedding_model,
  embedding vector NOT NULL,                -- dimension varies by model
  PRIMARY KEY (chunk_id, model_id)
);
-- Per-model partial HNSW index, created by migration/re-index job, e.g.:
-- CREATE INDEX ON chunk_embedding USING hnsw ((embedding::vector(768)) vector_cosine_ops) WHERE model_id = 1;

-- Understanding layer
CREATE TABLE paper_card (                   -- UND-1, one per level
  paper_id uuid REFERENCES paper ON DELETE CASCADE, level text,
  content jsonb NOT NULL,                   -- {problem, idea, analogy, how, results, why, limitations, citations[]}
  provider text, model text, prompt_version text,
  PRIMARY KEY (paper_id, level)
);
CREATE TABLE glossary_term (                -- UND-11, also drives click-a-term in the PDF
  id uuid PRIMARY KEY, paper_id uuid REFERENCES paper ON DELETE CASCADE,
  term text, term_norm text, aliases text[], first_chunk_id uuid REFERENCES chunk,
  short_def text, UNIQUE (paper_id, term_norm)
);

-- Deep-dive tree (section 6.4)
CREATE TABLE dive_node (
  id uuid PRIMARY KEY,
  profile_id uuid NOT NULL REFERENCES profile ON DELETE CASCADE,
  paper_id uuid NOT NULL REFERENCES paper ON DELETE CASCADE,
  parent_id uuid REFERENCES dive_node ON DELETE CASCADE,   -- NULL = root (from paper text)
  ref_node_id uuid REFERENCES dive_node ON DELETE SET NULL,-- KG-6: "same as" link to an earlier node
  origin text NOT NULL,                     -- term | passage | question | chat
  term text, term_norm text,                -- for term nodes
  question text,                            -- for free-form follow-ups (KG-9)
  anchor jsonb,                             -- selected passage / chunk ids it came from
  title text NOT NULL,
  level text NOT NULL,
  body_md text NOT NULL,                    -- explanation with [[term]] and [c:chunk-id] markers
  deeper_terms text[] NOT NULL DEFAULT '{}',-- KG-1
  citations uuid[] NOT NULL DEFAULT '{}',
  term_embedding vector,                    -- for fuzzy reuse matching
  got_it boolean NOT NULL DEFAULT false,    -- KG-10
  pinned boolean NOT NULL DEFAULT false,    -- KG-11
  provider text, model text, prompt_version text   -- LLM-11
);
CREATE INDEX dive_reuse ON dive_node (profile_id, paper_id, term_norm);
CREATE INDEX dive_children ON dive_node (parent_id);

-- Alternative versions when the user clicks Simpler / More technical / Analogy (KG-7)
CREATE TABLE dive_node_variant (
  id uuid PRIMARY KEY, node_id uuid REFERENCES dive_node ON DELETE CASCADE,
  kind text,                                -- simpler | technical | analogy | regenerate
  body_md text, provider text, model text
);

-- Notes and highlights (6.5)
CREATE TABLE highlight (
  id uuid PRIMARY KEY, profile_id uuid REFERENCES profile ON DELETE CASCADE,
  paper_id uuid REFERENCES paper ON DELETE CASCADE,
  page int, rects jsonb, quote text, color text
);
CREATE TABLE note (
  id uuid PRIMARY KEY, profile_id uuid REFERENCES profile ON DELETE CASCADE,
  paper_id uuid REFERENCES paper ON DELETE CASCADE,         -- NULL = global note
  anchor_type text,                         -- paper | highlight | chunk | dive_node
  anchor_id uuid,
  body_md text NOT NULL,
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', body_md)) STORED
);
CREATE TABLE note_link (                    -- [[links]] (NOTE-6)
  from_note uuid REFERENCES note ON DELETE CASCADE, target_text text, target_note uuid
);

-- Collections (LIB-4)
CREATE TABLE collection (id uuid PRIMARY KEY, profile_id uuid REFERENCES profile ON DELETE CASCADE, name text);
CREATE TABLE collection_paper (collection_id uuid REFERENCES collection ON DELETE CASCADE,
                               paper_id uuid REFERENCES paper ON DELETE CASCADE,
                               PRIMARY KEY (collection_id, paper_id));

-- Chat (UND-7)
CREATE TABLE chat_message (
  id uuid PRIMARY KEY, profile_id uuid, paper_id uuid REFERENCES paper ON DELETE CASCADE,
  role text, content_md text, citations uuid[], dive_node_id uuid, provider text, model text
);

-- AI settings and usage (6.8)
CREATE TABLE provider_credential (          -- LLM-4
  provider text PRIMARY KEY,                -- openai | anthropic | deepseek | ollama
  api_key_enc bytea,                        -- Fernet-encrypted with READIT_SECRET_KEY
  base_url text, enabled boolean NOT NULL DEFAULT false
);
CREATE TABLE task_model (                   -- LLM-2
  profile_id uuid REFERENCES profile ON DELETE CASCADE,
  task text,                                -- paper_card | explain | chat | popover | embed | judge
  provider text, model text, fallback_to_local boolean NOT NULL DEFAULT true,
  PRIMARY KEY (profile_id, task)
);
CREATE TABLE llm_usage (                    -- LLM-8
  id bigserial PRIMARY KEY, profile_id uuid, paper_id uuid, task text,
  provider text, model text, input_tokens int, output_tokens int,
  cost_usd numeric(10,5), latency_ms int, ok boolean, created_at timestamptz DEFAULT now()
);
CREATE TABLE budget (profile_id uuid PRIMARY KEY, monthly_limit_usd numeric(10,2));

-- Jobs (progress UI, ING-5)
CREATE TABLE job (
  id uuid PRIMARY KEY, paper_id uuid, kind text, state text, step text,
  pct smallint, error text
);

-- Feedback (success criteria: thumbs up/down stored locally)
CREATE TABLE feedback (id uuid PRIMARY KEY, profile_id uuid, target_type text, target_id uuid, rating smallint, comment text);
```

PDF files are stored on the `pdfs` volume as `/data/pdfs/<profile_id>/<sha256>.pdf`.

---

## 5. Ingestion Pipeline (worker)

### 5.1 Steps

```
import_paper ─▶ fetch/validate ─▶ parse ─▶ chunk ─▶ embed ─▶ terms+domain ─▶ paper_card ─▶ ready
                                                              (stream partial results to UI)
```

| Step | What it does | Tools |
|---|---|---|
| **fetch / validate** | arXiv ID/URL → `arxiv` package; DOI → Crossref metadata + open-access PDF (Unpaywall) when available. Check PDF magic bytes, ≤ 50 MB, page count ≤ 200, hash, duplicate check | `httpx`, `arxiv` |
| **parse** | Parser chain, first good result wins (score = text coverage + section count): 1) GROBID TEI (sections, authors, references), 2) pypdfium2 text + pdfplumber layout, 3) if text coverage < 20%: ocrmypdf/Tesseract then retry, 4) optional Marker add-on for equations | parser plugins |
| **chunk** | Section-aware chunks of ~350 tokens with 15% overlap; never cross section boundaries; equations, figure captions and tables become their own chunks; keep page + bounding box | plain Python |
| **embed** | Batch embed (32/batch) with the active embedding model | `LLMRouter.embed` |
| **terms + domain** | One structured LLM call per section: extract technical terms (term, aliases, short definition) → `glossary_term`. Domain check (ING-9) on title + abstract: DS/ML yes/no + score | `popover` task model |
| **paper card** | Map-reduce: summarize each section (structured), then build the card for the profile's default level. Other levels are generated on first request and cached | `paper_card` task model |

### 5.2 Progress and failure
- Each step updates `job` and publishes `{"paper_id", "step", "pct"}` on Redis channel `progress:<profile_id>`; the API relays it on `GET /api/events` (SSE).
- The library shows the paper as soon as metadata exists; the reader opens as soon as parsing finishes; the Paper Card appears when ready (ING-5).
- Celery retries network/LLM errors (3×, exponential backoff). A failed step sets `status=failed` with a readable error and a "Retry" button. Steps are idempotent (keyed by paper + step), so a retry resumes where it stopped.
- `worker` concurrency defaults to 2; LLM calls to Ollama are serialized by a Redis semaphore (`OLLAMA_MAX_PARALLEL`, default 1) so a local GPU is not overloaded.

---

## 6. AI Layer

### 6.1 Tasks and providers

| Task | Used for | Default (local) | Notes |
|---|---|---|---|
| `popover` | Click-a-term, term extraction, domain check | small model (e.g., 3–4B) | low latency |
| `explain` | Explain this, go deeper, Simpler/Technical/Analogy | 7–14B | streamed |
| `chat` | Ask the paper | 7–14B | streamed |
| `paper_card` | Paper Card, section summaries | 7–14B | background |
| `embed` | Chunk + term embeddings | `nomic-embed-text` | Ollama or OpenAI only (LLM-3) |
| `judge` | Eval harness only | user's choice | never used at runtime |

Default model names live in `config.py` and `.env.example`, not in code paths, and users can type any model ID (LLM-9).

LiteLLM model strings:

| Provider | Example string | Model list (LLM-9) |
|---|---|---|
| Ollama | `ollama_chat/<model>` (base URL from `OLLAMA_BASE_URL`) | `GET /api/tags` |
| OpenAI | `openai/<model>` | `GET /v1/models` |
| Anthropic | `anthropic/<model>` | `GET /v1/models` |
| DeepSeek | `deepseek/<model>` (OpenAI-compatible) | `GET /models` |

New providers (LLM-12) are added as an entry in `llm/providers.py`:

```python
@dataclass(frozen=True)
class ProviderSpec:
    name: str                    # "openai"
    litellm_prefix: str          # "openai/"
    needs_key: bool
    supports_embeddings: bool
    supports_json_schema: bool   # else: JSON-in-prompt + validate
    supports_prompt_cache: bool
    list_models: Callable[[ProviderConfig], Awaitable[list[str]]]
    is_local: bool               # Ollama = True (used by local_only lock)
```

### 6.2 `LLMRouter`

```python
class LLMRouter:
    async def stream(self, task: Task, messages: list[Msg], *, ctx: CallCtx) -> AsyncIterator[Delta]: ...
    async def structured(self, task: Task, messages: list[Msg], schema: type[BaseModel], *, ctx: CallCtx) -> BaseModel: ...
    async def embed(self, texts: list[str], *, ctx: CallCtx) -> list[list[float]]: ...
```

For every call it:
1. Resolves `task → (provider, model)` from `task_model` for the profile.
2. **Enforces the local-only lock**: if `paper.local_only` or global "offline mode" is on and the provider is not local, it switches to the local model, or refuses with a clear message if there is no local model.
3. **Checks the budget** (`llm_usage` sum for the month vs `budget`); a cloud call over the limit is refused, and a local fallback is offered.
4. Calls LiteLLM with a timeout (popover 20 s, explain 60 s, paper_card 300 s), passing `cache_control` hints only when the provider supports prompt caching (LLM-10).
5. On error: retries once, then falls back to Ollama if `fallback_to_local` is on (LLM-7), and labels the result "answered by local model".
6. Records tokens, cost (LiteLLM cost map; `null` for local) and latency in `llm_usage`. Keys and prompt text are never logged.

### 6.3 Structured output
- `structured()` uses native JSON schema / tool calling when the provider supports it; otherwise it puts the schema in the prompt and asks for JSON only.
- The output is validated with Pydantic. On failure: one repair attempt ("fix this JSON to match the schema"), then an error. This makes small local models reliable enough for term extraction and Paper Cards.

### 6.4 Explanation format and citations
Streamed explanations are Markdown with two inline markers:
- `[[softmax]]`: a go-deeper term (KG-1);
- `[c:3f2a…]`: a citation to a chunk ID (UND-8).

Each prompt gives the model the chunk IDs it may cite. After streaming, `citations.py`:
1. removes citations to chunk IDs that were not supplied (hallucinated IDs);
2. if no valid citation is left, marks the node `grounding = "general"` and the UI shows "General knowledge, not from this paper";
3. maps each valid ID to page + bounding box so clicking it scrolls the PDF and flashes the passage.

### 6.5 Prompts
- Jinja2 templates in `llm/prompts/`, one per task and level, e.g. `explain.j2`, `go_deeper.j2`, `paper_card_section.j2`, `paper_card_reduce.j2`, `chat.j2`, `terms.j2`, `domain.j2`.
- Each template has a `PROMPT_VERSION` stored on every generated row, so explanations can be regenerated when prompts improve (LLM-11).
- The system prompt states the reading level, the "use only the supplied excerpts, cite them, say when the paper does not say" rule, a DS/ML focus, and the output markers above.
- Reading levels: `new` (no jargon, everyday analogy, ≤ 150 words), `business` (impact and trade-offs, ≤ 200 words), `technical` (precise terms, may show the formula, ≤ 300 words).
- "Got it" terms (KG-10) are passed as "the reader already understands: …" so explanations do not repeat them.

---

## 7. Retrieval

Hybrid search inside one paper (or across the library for LIB-6):

```sql
-- vector part (k = 20)
SELECT c.id, 1 - (e.embedding::vector(768) <=> :q) AS score
FROM chunk_embedding e JOIN chunk c ON c.id = e.chunk_id
WHERE e.model_id = :active AND c.paper_id = :paper
ORDER BY e.embedding::vector(768) <=> :q LIMIT 20;

-- keyword part (k = 20)
SELECT id, ts_rank(tsv, websearch_to_tsquery('english', :text)) AS score
FROM chunk WHERE paper_id = :paper AND tsv @@ websearch_to_tsquery('english', :text)
ORDER BY score DESC LIMIT 20;
```

- Merge with **Reciprocal Rank Fusion** (k = 60), keep the top 6–8 chunks within a token budget (≈ 3k tokens for local models, 8k for cloud).
- Boosts: the chunk where the term first appears (`glossary_term.first_chunk_id`), the abstract and the section the user is reading.
- For go deeper, the query is `term + parent title + breadcrumb`, so "softmax" under "attention" retrieves the attention section rather than any mention of softmax.

---

## 8. Deep-Dive Explorer

### 8.1 Go deeper (`POST /api/dive/nodes`)

```
input: paper_id, parent_id?, origin (term|passage|question), term?/question?/anchor?, level

1. term_norm = normalize(term)            # lowercase, strip punctuation, singularize, resolve glossary alias
2. Reuse check (KG-6), same profile + paper:
     a. exact: dive_node with same term_norm (any level) → reuse
     b. fuzzy: cosine(term_embedding, existing) ≥ 0.92 → reuse
   On reuse:
     - if parent_id differs, create a lightweight link node: parent_id = parent, ref_node_id = existing,
       body copied by reference (no LLM call). The map draws it as a dashed "same as" edge.
     - if level differs, generate a level variant instead of a new node.
     - respond immediately with { reused: true, node }.
3. Retrieve chunks (section 7) for term + breadcrumb context.
4. Stream explanation with the `explain` task model (SSE).
5. On completion: parse [[terms]] → deeper_terms, validate citations, embed term, save node.
```

Questions (KG-9) are never merged by the reuse check unless they match exactly; they are always new child nodes.

### 8.2 Map, breadcrumbs, back/forward
- **Map** (KG-5): `GET /api/papers/{id}/dive-map` returns all nodes for the profile + paper as a flat list (`id, parent_id, ref_node_id, title, got_it, pinned`). The client builds the tree and lays it out with React Flow + `dagre` (top-down tree). Up to ~2,000 nodes per paper render without virtualization; beyond that, collapsed branches are lazy-loaded.
- **Breadcrumb** = ancestors of the current node (recursive CTE, or walked on the client from the map data).
- **Back/Forward** (KG-4) is a client-side history stack of node IDs (like a browser), stored per paper in `sessionStorage`. It is different from the tree: going back moves through *what you visited*, while the breadcrumb shows *where the node sits*. Keyboard: `⌘[` / `⌘]` (Ctrl on Windows/Linux), `Alt+↑` = parent.
- **Outline view** (KG-12): the same data as a nested, keyboard-navigable list with ARIA tree roles.

### 8.3 Variants (KG-7)
`POST /api/dive/nodes/{id}/variants {kind}` streams a re-explanation into `dive_node_variant`. The UI shows tabs: *Original · Simpler · Technical · Analogy*.

---

## 9. API

REST under `/api`, JSON, OpenAPI at `/api/openapi.json` (the frontend client is generated from it). Streaming endpoints use **SSE** (`text/event-stream`).

| Method & path | Purpose | Req. |
|---|---|---|
| `GET /api/health` | Liveness + dependency status (db, redis, grobid, ollama, providers) | — |
| `GET /api/events` | SSE: job progress and notifications for the profile | ING-5 |
| `POST /api/papers` | Upload PDFs (multipart, many files) | ING-1 |
| `POST /api/papers/import` | `{ "source": "arxiv:2106.09685" \| "doi:10.…" \| URL }` | ING-2 |
| `GET /api/papers` | List with `q`, `tag`, `status`, `year`, `collection`, `sort`, cursor paging | LIB-1..3 |
| `GET /api/papers/{id}` | Metadata, status, progress, in-scope flag | |
| `PATCH /api/papers/{id}` | Tags, reading status, progress, `local_only` | RD-3, LLM-6 |
| `DELETE /api/papers/{id}` | Delete paper and everything attached | |
| `GET /api/papers/{id}/pdf` | Stream the PDF (range requests) | RD-1 |
| `GET /api/papers/{id}/structure` | Sections + chunks with page/bbox | |
| `GET /api/papers/{id}/glossary` | Terms for click-a-term highlighting | UND-3, UND-11 |
| `GET /api/papers/{id}/card?level=` | Paper Card (generates if missing; may return `202` + job) | UND-1 |
| `POST /api/papers/{id}/popover` | `{term, level}` → short definition + analogy (cached) | UND-3 |
| `POST /api/papers/{id}/explain` *(SSE)* | `{chunk_ids \| selection, level}` → simplified rewrite; creates a root dive node | UND-4 |
| `POST /api/papers/{id}/chat` *(SSE)* | `{message, level}` → grounded answer | UND-7 |
| `GET /api/papers/{id}/dive-map` | All dive nodes (flat) | KG-5 |
| `POST /api/dive/nodes` *(SSE or JSON if reused)* | Go deeper / follow-up | KG-2, KG-6, KG-9 |
| `GET /api/dive/nodes/{id}` | Node + variants + children + notes | |
| `PATCH /api/dive/nodes/{id}` | `got_it`, `pinned`, `title` | KG-10, KG-11 |
| `DELETE /api/dive/nodes/{id}` | Prune branch | KG-11 |
| `POST /api/dive/nodes/{id}/variants` *(SSE)* | Simpler / technical / analogy / regenerate | KG-7, LLM-11 |
| `GET/POST/PATCH/DELETE /api/highlights` | Highlights | NOTE-1 |
| `GET/POST/PATCH/DELETE /api/notes` | Notes (`anchor_type`, `anchor_id`), search with `q` | NOTE-2..6 |
| `POST /api/notes/from-node/{node_id}` | Node → note in one click | KG-8, NOTE-5 |
| `GET/POST/PATCH/DELETE /api/collections` | Collections | LIB-4 |
| `GET /api/search?q=&mode=keyword\|semantic` | Library-wide search | LIB-2, LIB-6 |
| `GET /api/export/{kind}/{id}?format=md\|html\|pdf` | Paper Card, map, notes | ACC-5, KG-13, NOTE-7 |
| `POST /api/backup` / `POST /api/restore` | Full archive (zip: PDFs + JSON dump) | ACC-4 |
| `GET /api/settings/providers` | Providers, enabled state, masked keys | LLM-1, LLM-4 |
| `PUT /api/settings/providers/{name}` | Save key / base URL / enabled | LLM-4 |
| `POST /api/settings/providers/{name}/test` | Test connection | LLM-5 |
| `GET /api/settings/providers/{name}/models` | Model list | LLM-9 |
| `GET/PUT /api/settings/tasks` | Task → provider/model, fallback flag | LLM-2, LLM-7 |
| `PUT /api/settings/embedding` | Change embedding model → starts re-index job | LLM-3 |
| `GET /api/usage?period=month` / `PUT /api/settings/budget` | Usage meter and limit | LLM-8 |
| `POST /api/feedback` | Thumbs up/down on any explanation | Success criteria |
| `GET/POST /api/profiles`, `POST /api/auth/login`, `POST /api/auth/logout` | Local profiles (P1) | ACC-3 |

**SSE event types** for streamed AI output:

```
event: meta       data: {"node_id":"…","provider":"ollama","model":"…","reused":false}
event: delta      data: {"text":"Softmax turns a list of scores into "}
event: citation   data: {"chunk_id":"…","page":4,"bbox":[…]}
event: terms      data: {"terms":["exponential","probability distribution"]}
event: done       data: {"node":{…full node…},"usage":{"in":1830,"out":212,"cost_usd":null}}
event: error      data: {"code":"budget_exceeded","message":"…","fallback_available":true}
```

Error codes: `provider_auth`, `provider_rate_limit`, `provider_no_credit`, `model_not_found`, `budget_exceeded`, `local_only_blocked`, `timeout`, `parse_failed`.

---

## 10. Frontend

| Concern | Choice |
|---|---|
| Framework | React 18 + TypeScript + Vite, React Router |
| Server state | TanStack Query (cache, retries); SSE via `@microsoft/fetch-event-source` (supports POST) |
| UI state | Zustand (reading level, pane layout, dive history stack) |
| Styling | Tailwind CSS + Radix UI primitives (accessible popovers, dialogs, tabs) |
| PDF | `react-pdf` (PDF.js) with text layer; custom highlight and citation-flash layers |
| Map | React Flow + `dagre` layout |
| Notes | TipTap with Markdown, `[[link]]` extension and mention-style autocomplete |
| Markdown rendering | `react-markdown` + `remark-math`/`rehype-katex` for formulas; custom renderers for `[[term]]` and `[c:id]` |
| API client | Generated from OpenAPI (`openapi-typescript`) |
| Tests | Vitest + Testing Library; Playwright end-to-end against the compose stack with the fake LLM |

**Routes:** `/` Library · `/paper/:id` Reader (PDF · Plain view · Context panel tabs: Card, Dive, Notes, Chat) · `/paper/:id/dive/:nodeId` (deep link, makes back/forward work with the browser too) · `/notes` · `/settings/{providers,models,usage,profile}` · `/onboarding`.

**Click-a-term (UND-3):** after a page renders, the text layer is scanned for glossary terms and aliases (Aho–Corasick matcher in a Web Worker) and matches are wrapped in clickable spans. Clicking opens a Radix popover backed by `POST /popover`, with "Go deeper" and "Add note".

**Theming and accessibility:** CSS variables for light/dark, adjustable font size, optional OpenDyslexic font (OFL licence). Every interactive element is keyboard reachable; the map has an outline alternative; AI streaming regions use `aria-live="polite"`.

---

## 11. Security and Privacy

| Topic | Design |
|---|---|
| Network exposure | `web` binds to `127.0.0.1` by default. LAN mode (`READIT_BIND=0.0.0.0`) is refused at start-up unless at least one profile has a password. All other services are on the internal Docker network only |
| Auth | Single-user mode: no login, one implicit profile. Profiles mode: argon2id passwords, HTTP-only `SameSite=Strict` session cookie, CSRF token on mutating requests, login rate limit |
| API keys | Stored Fernet-encrypted (`api_key_enc`) with `READIT_SECRET_KEY` (generated into `.env` on first run if missing). Returned only masked (`sk-…abcd`). Excluded from logs, error messages, backups (unless the user ticks "include keys") |
| Uploads | Magic-byte check, size and page limits, parsing only in the worker container with CPU/memory limits and a per-file timeout; PDFs are never executed or rendered server-side beyond text extraction |
| Outbound traffic | Only to: configured AI providers, arXiv, Crossref/Unpaywall, Ollama model registry (on model pull). A visible "Offline mode" switch blocks all of them except local Ollama |
| Prompt injection from papers | Paper text is passed as quoted data in a delimited block; the system prompt says to ignore instructions inside excerpts; AI output is rendered as sanitized Markdown (no raw HTML, no scripts, links shown with full URL) |
| Company networks | Networks that inspect HTTPS (Zscaler etc.) re-sign traffic with a company root certificate the containers do not trust. Extra PEM roots in `certs/` (mounted at `/certs`) are merged with the public roots into `/data/ca-bundle.pem` at start-up and used by every outbound call (httpx and LiteLLM). Certificate failures get their own error code, `tls_untrusted`, with instructions |
| Telemetry | None (OSS-6). Logs stay in the containers |
| Dependencies | Renovate updates, `pip-audit` and `npm audit` in CI, Trivy image scan on release |

---

## 12. Configuration (`.env.example`)

```dotenv
# --- Core ---
READIT_PORT=8080
READIT_BIND=127.0.0.1            # 0.0.0.0 = LAN mode (requires profile passwords)
READIT_SECRET_KEY=               # generated on first run if empty
POSTGRES_PASSWORD=change-me
READIT_MODE=single               # single | profiles
OFFLINE_MODE=false

# --- Local models (Ollama) ---
OLLAMA_BASE_URL=http://ollama:11434   # macOS: http://host.docker.internal:11434
OLLAMA_MAX_PARALLEL=1
DEFAULT_MODEL_POPOVER=ollama_chat/<small-model>
DEFAULT_MODEL_EXPLAIN=ollama_chat/<medium-model>
DEFAULT_MODEL_CHAT=ollama_chat/<medium-model>
DEFAULT_MODEL_PAPER_CARD=ollama_chat/<medium-model>
DEFAULT_EMBED_MODEL=ollama/nomic-embed-text

# --- Cloud providers (optional; can also be set in the UI) ---
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
DEEPSEEK_API_KEY=
MONTHLY_BUDGET_USD=              # empty = no limit

# --- Parsing ---
GROBID_URL=http://grobid:8070
OCR_ENABLED=true
MAX_UPLOAD_MB=50
WORKER_CONCURRENCY=2
```

Settings saved in the UI are stored in the database and override `.env` values.

---

## 13. Testing and Evaluation

| Level | What | How |
|---|---|---|
| Unit | Chunking, term normalization, reuse matching, citation checker, router rules (local-only, budget, fallback) | pytest |
| Integration | API + Postgres/pgvector + Redis | pytest + testcontainers |
| AI contract | Every prompt renders, output parses into its schema | `FakeLLM` provider that replays recorded responses (cassettes); no network in CI |
| Golden tests | Fixed set of 5 open-access papers → parsed structure snapshot | pytest snapshot |
| End-to-end | Upload → Paper Card → click term → go deeper 3 levels → back → note | Playwright against `docker compose` with `FakeLLM` |
| **Quality eval** | 20 open-access DS/ML papers × ~15 questions/terms; metrics: faithfulness (judge model checks each claim against cited chunks), citation validity, readability (Flesch score per level), reuse accuracy | `eval/run.py --provider … --model …`; outputs an HTML report; runs on demand and nightly for maintainers with keys |

A prompt change must not lower faithfulness by more than 2 points on the eval set (checked in the PR by a maintainer-triggered workflow).

---

## 14. CI/CD and Release (GitHub Actions)

| Workflow | Trigger | Steps |
|---|---|---|
| `ci.yml` | PR, push | ruff, mypy, pytest (unit + integration), eslint, tsc, vitest, build images, Playwright e2e |
| `licence.yml` | PR | `pip-licenses` + `license-checker` (npm): allow-list MIT, BSD, Apache-2.0, ISC, MPL-2.0, PSF, OFL (fonts); fail on GPL/AGPL/SSPL in the default images |
| `security.yml` | PR, weekly | gitleaks (secrets), pip-audit, npm audit, Trivy |
| `release.yml` | tag `v*` | release-please changelog, `docker buildx` multi-arch (amd64, arm64) → GHCR, GitHub Release notes |
| `docs.yml` | push to main | MkDocs Material → GitHub Pages |

Versioning: SemVer. Database migrations are forward-only and tested on upgrade from the previous release.

---

## 15. Performance Budget

| Operation | Target (GPU / Apple Silicon) | Target (CPU only) | Approach |
|---|---|---|---|
| Open reader (20-page paper) | ≤ 1.5 s | ≤ 1.5 s | PDF range requests, lazy page render |
| Popover | ≤ 2 s | ≤ 6 s | Glossary pre-computed at import; small model; cache |
| Go deeper: first token | ≤ 3 s | ≤ 10 s | Retrieval ≤ 150 ms; streaming |
| Reused node (KG-6) | ≤ 300 ms | ≤ 300 ms | No LLM call |
| Map navigation | ≤ 300 ms | ≤ 300 ms | Client-side tree |
| Paper Card (20 pages) | ≤ 90 s | ≤ 5 min | Background map-reduce; partial sections shown as they finish |
| Hybrid retrieval | ≤ 150 ms | ≤ 150 ms | HNSW + GIN indexes |

---

## 16. Work Breakdown (MVP ≈ 12–14 weeks)

| Weeks | Milestone | Deliverables |
|---|---|---|
| 1–2 | **Foundation** | Repo, licence files, compose stack, CI, Alembic, profile (single mode), health page, provider settings + test connection, `LLMRouter` with all four providers + `FakeLLM` |
| 3–4 | **Ingestion** | Upload + arXiv/DOI import, parser chain (GROBID, pypdfium2, pdfplumber, OCR), chunking, embeddings, progress SSE, library list/search/filters |
| 5–6 | **Reader + Paper Card** | 3-pane reader, PDF viewer with citation flash, Paper Card (map-reduce), reading-level slider, glossary + click-a-term popovers |
| 7–8 | **Explain + Chat** | Explain-this, Ask-the-paper, citation checker, hybrid retrieval, structured output + repair |
| 9–10 | **Deep-Dive Explorer** | Go deeper, reuse detection, variants, map (React Flow), outline view, breadcrumbs, back/forward, deep links |
| 11 | **Notes** | Highlights, notes anchored to passage/node/paper, node → note, notes hub |
| 12 | **Hardening** | Local-only lock, offline mode, usage meter, security review, accessibility pass, performance tuning |
| 13–14 | **Release** | Eval set + report, docs site, multi-arch images, v0.1.0 release |

---

## 17. Key Decisions (ADR summary)

| # | Decision | Alternatives considered | Reason |
|---|---|---|---|
| 1 | PostgreSQL + pgvector for everything | Neo4j, Qdrant, Chroma | One service to run and back up; the dive map is a simple tree |
| 2 | LiteLLM for providers | Each provider's SDK, LangChain | One interface, streaming, cost data, MIT licence, small surface |
| 3 | Celery + Redis | RQ, Dramatiq, arq | Mature retries, chains and concurrency control; Redis is also used for pub/sub |
| 4 | SSE, not WebSockets | WebSockets | One-way streaming is enough, works through nginx and HTTP proxies simply |
| 5 | React SPA, not a Python UI framework | Streamlit, NiceGUI, HTMX | PDF text layer, popovers and an interactive map need a rich client |
| 6 | Permissive parsers by default, copyleft as add-ons | Bundle Marker/PyMuPDF | Keeps the Apache-2.0 images clean |
| 7 | Reuse by term + embedding, link nodes instead of duplicates | Always new node; global concept table | Matches KG-6 while keeping the map a private, per-paper tree |
| 8 | Ollama native on macOS | Ollama in Docker on macOS | Docker on macOS cannot use the Mac GPU |

## 18. Technical Open Questions

1. **Default local models:** choose and benchmark specific small (popover) and medium (explain/card) models on the eval set before v0.1.0; record them in `.env.example`.
2. **ocrmypdf dependencies:** ocrmypdf calls Ghostscript (AGPL-3.0) as a separate program. Confirm that shipping it in the image as a separate executable is acceptable, or make OCR an optional add-on too.
3. **GROBID image on arm64:** confirm the chosen GROBID image runs on Apple Silicon/arm64; otherwise default to "lite" parsing on arm64.
4. **Re-index cost:** switching embedding model re-embeds every chunk; decide whether to keep the old embeddings until the new index finishes (current design: yes).
