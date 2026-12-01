# readIT — Product Requirements Document (v0.3)

> *Make data science research readable for everyone.*

| | |
|---|---|
| **Status** | v0.3 — core interaction redefined as "Ask on the page" (6.0) |
| **Date** | 2026-11-30 |
| **Owner** | Product / Solution Architecture |

---

## 1. Vision

Data science papers hold valuable ideas, but they are written for specialists: dense notation, unexplained jargon, and assumed background knowledge. **readIT** turns a paper into a guided, explorable learning experience. Non-technical readers (product managers, executives, analysts, students, journalists) can understand **what** a paper says, **why** it matters, and **how** its ideas connect, without having to learn the math first.

**Core metaphor:** *A paper is a map, not a wall of text.* Every concept is a place you can visit, zoom into, and come back from.

## 2. Problem Statement

| Pain | Who feels it | Today's workaround |
|---|---|---|
| Jargon and notation block understanding | Non-technical readers | Googling every term, giving up |
| No sense of "what's the big idea?" | Execs, PMs | Asking a data scientist |
| Concepts depend on other concepts (rabbit holes) | Learners | Many open tabs, lost context |
| Notes scattered across PDFs and tools | Everyone | Sticky notes, Notion, margins |
| Hard to tell if a paper is relevant or credible | Decision makers | Reading the abstract and hoping |

## 3. Target Users (Personas)

1. **Priya, Product Manager.** Needs to judge whether a new technique (e.g., "RAG", "diffusion") matters for her roadmap. Has 20 minutes. Wants the bottom line and the business implication.
2. **Marcus, Executive.** Wants a 1-page brief and talking points. Never reads formulas.
3. **Lena, Career switcher / student.** Wants to *actually learn*. Willing to go deep, and needs scaffolding from basics up.
> **Primary focus (decided):** individual learners, with Lena and Priya as the lead personas. MVP design choices favor self-paced learning (deep dives, "Got it" marks, progress) over collaboration.

4. **Sam, Data Scientist (secondary, v2).** Curates papers for a team, adds expert annotations, and shares collections.

## 4. Goals and Non-Goals

**Goals**
- G1: A non-technical user understands a paper's core contribution in **≤ 10 minutes**.
- G2: Any term or concept is explainable **in one click**, at the reader's chosen level.
- G3: Users can **go deeper** from any explanation, as many levels as they want, and move back and forth through that path reliably.
- G4: Personal notes and highlights are attached to the exact place they refer to.
- G5: Explanations are **grounded** in the paper, with citations to page and section.

**Non-Goals (v1)**
- Authoring or peer review of papers.
- Full LaTeX editing or reproducing experiments or code.
- Replacing a reference manager such as Zotero (import/export only).

## 5. Key Concepts (Domain Model)

| Entity | Description |
|---|---|
| **Paper** | Uploaded or imported PDF plus metadata (title, authors, venue, year, DOI/arXiv ID, tags) |
| **Section / Chunk** | Parsed structure: abstract, sections, figures, tables, equations, references |
| **Dive Node** | One explanation the user asked for: a term, passage or question (e.g., "What is attention?"), with its answer at the chosen reading level and citations to the paper |
| **Dive Link** | Parent → child: the user asked a deeper question from inside an explanation ("…and what is softmax?"). Together the nodes form the user's private **Deep-Dive Map** for a paper |
| **Explanation** | A generated description of a concept or passage at a reading level, with source citations |
| **Note** | User annotation anchored to a paper location, a concept, or a dive node |
| **Collection** | A user-curated group of papers (e.g., "LLM Evaluation") |
| **Trail** | The breadcrumb path through the user's current dive (Paper > Attention > Softmax) |

## 6. Functional Requirements

Priority: **P0** = MVP, **P1** = v1.x, **P2** = later.

### 6.0 Core: Ask on the page (question trees)
**This is the heart of readIT.** The reader opens the PDF inside readIT, selects something, and asks. Every
question and answer is a box. Follow-ups grow **down**; the **+** on any answer starts a new direction to the
**right**. Everything is saved, so the reader can come back and walk the tree again.

```
┌──────────────┬─────────────────────────────────────────────┐
│  PDF         │  p.1 "The dominant sequence…"   (selection)  │
│  ▓selected▓──┼─▶┌──────────────┐                            │
│              │  │ Q: explain…  │                            │
│              │  │ A: ……     (+)├──▶┌───────────────┐        │
│              │  └──────┬───────┘   │ Q: what is    │        │
│              │  ┌──────┴───────┐   │ attention?    │        │
│              │  │ Q: follow-up │   │ A: ……      (+)│        │
│              │  │ A: ……     (+)│   └──────┬────────┘        │
│              │  └──────────────┘   [ ask a follow-up… ]     │
└──────────────┴─────────────────────────────────────────────┘
```

| ID | Requirement | Pri |
|---|---|---|
| ASK-1 | Open the paper's PDF inside readIT (zoom, scroll), side by side with the question canvas | P0 |
| ASK-2 | **Select text** in the PDF → "Ask about this" → type a question (or pick a suggestion) | P0 |
| ASK-3 | **Select an area** (figure, table, formula) by dragging a box → ask about it; the image goes to a vision-capable model | P0 |
| ASK-4 | Each question and its answer appear as one **box**; answers stream in and cite pages, e.g. "(p. 4)", which scroll the PDF | P0 |
| ASK-5 | **Follow-up** questions are asked below the last box of a column and continue that conversation | P0 |
| ASK-6 | Every answer box has a **+** on its right edge: it opens a new column to the right that asks about **that specific answer** | P0 |
| ASK-7 | Answers use: the selection, the path of questions above it, and the most relevant passages of the paper | P0 |
| ASK-8 | Everything is **saved**: selections are highlighted in the PDF with a marker; clicking a marker or picking from "Your questions" reopens its tree | P0 |
| ASK-9 | Delete a question (and everything asked from it) or a whole selection; retry an answer that failed | P0 |
| ASK-10 | "Explain for" level (new / business / technical) changes how answers are written | P0 |
| ASK-13 | Answer boxes have a fixed height and scroll inside; long answers fade out with "Read full answer" | P0 |
| ASK-14 | **Reading view**: open any answer full-size over the canvas; see the path that led to it, jump to anything asked from it, and ask a follow-up or a new direction right there | P0 |
| ASK-15 | Clicking a highlighted passage or area in the PDF opens its questions | P0 |
| ASK-16 | The selection from the PDF is the first box of the tree, with arrows to the questions asked about it | P0 |
| ASK-17 | **Overview** (default when opening): every question as a small tile with arrows, to see all paths at once; click a tile to read and continue in the reading view. **Answers** shows full boxes | P0 |
| ASK-11 | Export a question tree as Markdown | P1 |
| ASK-12 | Search across all saved questions and answers in the library | P1 |

### 6.1 Paper Ingestion
| ID | Requirement | Pri |
|---|---|---|
| ING-1 | Upload PDF via drag-and-drop or file picker (≤ 50 MB, multiple at once) | P0 |
| ING-2 | Import by arXiv URL/ID or DOI; fetch PDF and metadata automatically | P0 |
| ING-3 | Parse structure: title, authors, abstract, sections, figures, tables, equations, references | P0 |
| ING-4 | OCR fallback for scanned PDFs | P1 |
| ING-5 | Show progress ("Reading… Finding key terms… Writing your Paper Card…") with partial results early | P0 |
| ING-6 | Detect duplicates (same DOI/arXiv ID/hash) | P1 |
| ING-9 | Domain check: classify each paper as DS/ML or not; warn on out-of-scope papers without blocking them | P0 |
| ING-7 | **Discover feed** (implemented): new DS/AI/ML papers from arXiv categories, research organisations via OpenAlex (Google, Google DeepMind, NVIDIA, Anthropic, OpenAI, Meta, Microsoft, Apple; editable), Hugging Face trending, and company blogs/research pages. Only titles, authors and abstracts are collected; the PDF is downloaded on "Add to library". Refreshes every few hours, respects robots.txt | P0 |
| ING-8 | Import from Zotero or BibTeX | P2 |

### 6.2 Library (Paper List)
| ID | Requirement | Pri |
|---|---|---|
| LIB-1 | List or grid of papers with title, authors, year, tags, reading status, and a one-line summary | P0 |
| LIB-2 | Search across titles, full text, notes, and concepts | P0 |
| LIB-3 | Filters: tag, status (To read / Reading / Done), year, collection, difficulty | P0 |
| LIB-4 | Collections and tags; drag papers into collections | P1 |
| LIB-5 | "Difficulty meter" and estimated plain-language read time per paper | P1 |
| LIB-6 | Semantic search ("papers about making models smaller") | P1 |

### 6.3 Understanding Layer (the core value)
| ID | Requirement | Pri |
|---|---|---|
| UND-1 | **Paper Card**: a one-page plain-language brief covering *The problem, The idea, How it works (analogy), Results, Why it matters, Limitations* | P0 |
| UND-2 | **Reading-level slider**: *Explain like I'm new* / *Business reader* / *Technical*. All explanations adapt | P0 |
| UND-3 | **Click any term** in the PDF or text to see a popover with a definition, an analogy, and links to "Go deeper" and "Add note" | P0 |
| UND-4 | **Select any passage** and choose "Explain this" to get a simplified rewrite next to the original | P0 |
| UND-5 | **Equation translator**: turns a formula into words ("this says the error is the average squared distance…") with a visual where possible | P1 |
| UND-6 | **Figure and table explainer**: what the chart shows and the key takeaway | P1 |
| UND-7 | **Ask the paper** chat. Answers cite page and section; says "the paper doesn't say" when the answer isn't in the paper | P0 |
| UND-8 | Every generated explanation shows **source anchors** that scroll the PDF to the cited passage | P0 |
| UND-9 | "Check my understanding" quiz (3–5 questions) | P2 |
| UND-10 | Audio summary (listen mode) | P2 |
| UND-11 | Glossary per paper, auto-built, editable | P1 |

### 6.4 Deep-Dive Explorer (the "knowledge graph")
> **Superseded by 6.0 for the MVP.** The question tree in 6.0 *is* the knowledge graph: down = follow-up,
> right (+) = go deeper on an answer. The requirements below remain as ideas for later versions.

The knowledge graph is **not** a shared or pre-built concept database. It is the **user's own chain of deeper explanations**. Every explanation highlights the terms inside it. Clicking one ("go deeper") creates a child explanation, which has its own clickable terms, and so on. The resulting tree or graph is private to the user and to the paper.

| ID | Requirement | Pri |
|---|---|---|
| KG-1 | Every explanation (popover, "Explain this", chat answer) marks the technical terms inside it as **"go deeper"** links | P0 |
| KG-2 | Clicking a "go deeper" link creates a **child Dive Node** with an explanation at the current reading level, grounded in the paper where possible | P0 |
| KG-3 | Unlimited depth: a child can be explored further (attention → softmax → exponential → …) | P0 |
| KG-4 | **Back / Forward** buttons, keyboard shortcuts (⌘[ ⌘]), and a visible **breadcrumb trail** of the current dive path | P0 |
| KG-5 | **Deep-Dive Map**: a visual tree of everything the user has explored for this paper. Click any node to jump back to it; siblings show alternative branches | P0 |
| KG-6 | **Repeated questions reuse the existing node.** Asking about the same term again opens the earlier explanation instead of creating a duplicate, and the map shows a link to it | P0 |
| KG-7 | Each node offers "Simpler", "More technical" and "Give me an analogy" to re-explain in place | P0 |
| KG-8 | Attach notes to any node; turn a node into a note in one click | P0 |
| KG-9 | Ask a free-form follow-up from any node ("why does this matter here?"); it becomes a child node | P0 |
| KG-10 | Mark a node "Got it" so the map shows what you have understood and later explanations assume it | P1 |
| KG-11 | Prune, rename or pin nodes in your own map | P1 |
| KG-12 | List / outline view of the map (accessibility, small screens) | P0 |
| KG-13 | Export the map as an outline (Markdown) or image | P1 |

### 6.5 Notes and Annotations
| ID | Requirement | Pri |
|---|---|---|
| NOTE-1 | Highlight text in the PDF in colors, with optional note | P0 |
| NOTE-2 | Notes can anchor to a passage, figure, concept node, or the paper as a whole | P0 |
| NOTE-3 | Rich text notes (markdown, links, images) | P0 |
| NOTE-4 | Notes panel per paper; global "All notes" view, searchable and filterable | P0 |
| NOTE-5 | Turn a generated explanation into a note in one click | P0 |
| NOTE-6 | Link notes to each other and to concepts (`[[Concept]]` syntax) | P1 |
| NOTE-7 | Export notes and brief as Markdown or PDF; sync to Notion or Obsidian | P1 |
| NOTE-8 | Shared or team notes with comments | P2 |

### 6.6 Reader Experience
| ID | Requirement | Pri |
|---|---|---|
| RD-1 | Three-pane layout: **Original PDF**, **Plain-language view**, **Context panel** (deep dives, notes, chat). Panes are collapsible | P0 |
| RD-2 | Synced scrolling between the original and the simplified view | P1 |
| RD-3 | Reading progress per paper; resume where I left off | P0 |
| RD-4 | Focus mode (single pane, larger type) | P1 |
| RD-5 | Dark mode, adjustable font, dyslexia-friendly font option | P1 |

### 6.7 Profiles and Local Access
readIT runs **locally on the user's own machine** (see section 10), so there is no public sign-up.

| ID | Requirement | Pri |
|---|---|---|
| ACC-1 | Single-user mode by default: open `http://localhost:<port>` and start, with no login | P0 |
| ACC-2 | Onboarding: pick interests and self-assessed level, which sets the default reading level | P0 |
| ACC-3 | Optional local profiles with password (e.g., family or a shared lab machine), each with its own library, notes and maps | P1 |
| ACC-4 | Export or import the whole library (PDFs, notes, maps) as one archive, for backup or moving to another machine | P1 |
| ACC-5 | Export a Paper Card or deep-dive map as Markdown, HTML or PDF to share manually | P1 |

### 6.8 AI Providers (Bring Your Own Model)
readIT works with a **local model by default** and with **cloud providers the user chooses**: Ollama (local), OpenAI, Anthropic and DeepSeek.

| ID | Requirement | Pri |
|---|---|---|
| LLM-1 | Supported providers in v1: **Ollama** (local, default), **OpenAI**, **Anthropic**, **DeepSeek** | P0 |
| LLM-2 | Settings page: choose provider and model per task. Tasks are *Paper Card*, *Explanations / go deeper*, *Chat*, *Quick popovers*. Example: a small local model for popovers and a large cloud model for the Paper Card | P0 |
| LLM-3 | **Embeddings** are configured separately: Ollama (local, default) or OpenAI. Anthropic and DeepSeek have no embedding API, so they are chat-only | P0 |
| LLM-4 | API keys are entered in Settings or `.env`, stored only on the local machine (encrypted at rest in the database), masked in the UI, and never logged | P0 |
| LLM-5 | "Test connection" button per provider; clear errors for a bad key, missing model, rate limit or no credit | P0 |
| LLM-6 | **Privacy notice:** when a cloud provider is selected, the UI shows that paper text and questions will be sent to that provider. Optional per-paper "local only" lock | P0 |
| LLM-7 | **Fallback:** if a cloud call fails, optionally retry on the local Ollama model | P1 |
| LLM-8 | **Usage and cost meter:** tokens and estimated cost per provider, per paper and per month, with an optional monthly spending limit | P1 |
| LLM-9 | Model list is fetched from each provider where possible; any model ID can also be typed in, so new models work without a code change | P0 |
| LLM-10 | Prompts are provider-neutral. Provider-specific features (e.g., prompt caching) are used when available, never required | P1 |
| LLM-11 | Changing the model does not delete existing explanations. Each explanation records which provider and model wrote it, and can be regenerated | P1 |
| LLM-12 | Adding a new provider (e.g., Gemini, Mistral, any OpenAI-compatible server) needs only a config entry or small adapter, documented for contributors | P1 |

### 6.9 Open-Source Project
| ID | Requirement | Pri |
|---|---|---|
| OSS-1 | Public GitHub repository under the **Apache-2.0** licence (`LICENSE` + `NOTICE` files), `README`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md` | P0 |
| OSS-2 | Quick start: `git clone` → copy `.env.example` → `docker compose up`. Works on macOS, Linux and Windows (WSL2) | P0 |
| OSS-3 | Prebuilt multi-architecture images (amd64, arm64) published to GitHub Container Registry on each release | P0 |
| OSS-4 | CI with GitHub Actions: lint (ruff, eslint), type checks (mypy, tsc), tests (pytest, Playwright), image build, dependency licence scan | P0 |
| OSS-5 | Semantic versioning, changelog, tagged releases | P0 |
| OSS-6 | **No telemetry.** No data is sent anywhere except to the AI provider and paper sources the user configures | P0 |
| OSS-7 | Docs site (MkDocs Material): user guide, configuration, provider setup, architecture, how to add a provider or parser | P1 |
| OSS-8 | Sample open-access DS/ML papers and a public **eval set** so contributors can check explanation quality before merging prompt changes | P1 |
| OSS-9 | Clean plugin points: LLM providers, PDF parsers, export formats | P1 |
| OSS-10 | Issue and PR templates; "good first issue" labels | P1 |

## 7. Key User Flows

**Flow A: "Should I care about this paper?" (Priya, 10 min)**
1. Paste arXiv link, then see the progress animation.
2. Paper Card appears: problem, idea, analogy, results, why it matters.
3. Clicks "Retrieval" and the popover explains it. Clicks "Go deeper".
4. A deeper explanation of *Retrieval* opens, with *Embeddings* and *Vector search* marked as go-deeper links. She clicks *Embeddings*, reads it, then presses **Back**.
5. Saves the brief as a note in her collection and exports it as a PDF for her team.

**Flow B: Deep learning (Lena)**
1. Opens "Attention Is All You Need" and sets the level to *Explain like I'm new*.
2. Selects the attention formula and chooses **Explain this** to get a word walkthrough with a visual.
3. Goes deeper step by step, *Attention → Softmax → Exponential*, then opens the **Deep-Dive Map** to see her whole path and jump back to *Attention*.
4. Marks "Vectors" and "Dot product" as known. Takes notes along the way linked with `[[Softmax]]`.

**Flow C: Curator (Sam)**
1. Bulk-uploads 15 PDFs into the "LLM Evaluation" collection.
2. Adds expert notes and exports the collection (v2).

## 8. UX and Design Principles

1. **Plain first, depth on demand.** Default to simple; technical detail is always one click away, never forced.
2. **Never lose your place.** Breadcrumbs, back/forward, and "return to paper" are always visible.
3. **Show your sources.** Every AI sentence can be traced to the paper. Trust is the product.
4. **Analogies over abstractions.** Each concept gets an everyday analogy.
5. **Calm interface.** Generous whitespace, progressive disclosure, no wall of features.
6. **Learner's memory.** The app remembers what you know and adapts.

**Key screens:** Library · Paper Reader (3-pane) · Paper Card · Deep-Dive Explorer and Map · Notes Hub · Onboarding · Settings.

**Deep-Dive Explorer wireframe:**
```
 ◀ Back  ▶ Forward    Paper > Attention > Softmax > [Exponential]
┌─────────────────────────┬──────────────────────────────────────┐
│ DEEP-DIVE MAP           │  EXPONENTIAL            [Simpler]    │
│                         │                         [Analogy]    │
│ • Attention             │  "A number that grows faster and     │
│   ├─ Query/Key/Value    │   faster, like compound interest.    │
│   └─ Softmax            │   Softmax uses it so big scores      │
│       └─ ▶Exponential   │   stand out from small ones."        │
│ • Embedding  ✓ Got it   │                                      │
│                         │  Go deeper: [growth rate] [e ≈ 2.718]│
│                         │  📄 p.4 §3.2   📝 Add note   ✓ Got it │
└─────────────────────────┴──────────────────────────────────────┘
```

## 9. Non-Functional Requirements

| Area | Requirement |
|---|---|
| **Deployment** | Runs locally with **Docker Compose**: one `docker compose up` starts everything. No cloud account needed |
| **Hardware** | Minimum: 4 CPU cores, 16 GB RAM, 30 GB free disk (models + papers). Recommended: 32 GB RAM, or an NVIDIA GPU with ≥ 8 GB VRAM, or Apple Silicon |
| **Performance** | With GPU or Apple Silicon: Paper Card ≤ 90 s for a 20-page paper, go-deeper explanation starts streaming ≤ 3 s. CPU only: Paper Card ≤ 5 min (runs in the background), explanations start streaming ≤ 10 s. Map navigation ≤ 300 ms always |
| **Scale** | One machine, 1–5 local profiles, up to ~2,000 papers per profile |
| **Offline / privacy** | With Ollama, works **fully offline** after setup (except arXiv/DOI import). With OpenAI, Anthropic or DeepSeek selected, only the text needed for each request is sent to that provider (LLM-6). No telemetry |
| **Security** | Binds to `localhost` only by default; LAN access is an explicit opt-in setting with profile passwords required |
| **Data safety** | All data in named Docker volumes; one-click backup/export (ACC-4); database migrations run automatically on upgrade |
| **Accuracy** | ≥ 90% of explanations rated "faithful to the paper" on a local eval set of DS/ML papers; citations required |
| **Accessibility** | WCAG 2.2 AA; keyboard-navigable deep-dive map; screen-reader outline view |
| **Copyright** | Papers stay on the user's machine; open-access sources are preferred for import |
| **Platforms** | **v1: web only**, served locally. Desktop browsers (latest Chrome, Edge, Safari, Firefox), tablet-friendly, usable at phone width on the same network if LAN access is on. Host OS: macOS, Linux, Windows (WSL2) |
| **Licensing** | Published as open source. Default Docker images contain only dependencies with licences compatible with the chosen project licence; copyleft tools (Marker GPL-3.0, PyMuPDF AGPL-3.0) are optional add-ons, not bundled (see 10.1). Automated licence scan in CI |

## 10. Solution Architecture (Local, Docker, Python + Open Source)

```
                     Browser  →  http://localhost:8080
                                   │
┌──────────────────────── docker compose ─────────────────────────┐
│                                                                 │
│  web (nginx)                                                    │
│   └ React + Vite SPA: PDF.js · React Flow · TipTap · Tailwind   │
│                │ /api (REST + SSE streaming)                    │
│  api (Python, FastAPI)                                          │
│   └ Library · Reader · Dive · Notes · Chat · Profiles           │
│        │                │                    │                  │
│  worker (Python, Celery)│   LiteLLM → llm (Ollama, local)       │
│   └ ingest → parse →    │               ├ chat model (7–14B)    │
│     chunk → embed →     │               └ embedding model       │
│     Paper Card          │          → OpenAI / Anthropic /       │
│                         │            DeepSeek (optional, HTTPS) │
│        │                │                                       │
│  grobid  (PDF structure, references)                            │
│  redis   (task queue, cache)                                    │
│  postgres + pgvector  (metadata, notes, dive tree, vectors,     │
│                        full-text search)                        │
│                                                                 │
│  volumes: pdfs/ · pgdata/ · models/                             │
└─────────────────────────────────────────────────────────────────┘
```

### 10.1 Component choices

| Layer | Tool (open source) | Why |
|---|---|---|
| Frontend | React + Vite + TypeScript, Tailwind | Rich reader UI that a Python-only UI cannot do well |
| PDF viewing | PDF.js (react-pdf) | Text layer for highlights and click-a-term |
| Deep-Dive Map | React Flow | Interactive tree, pan/zoom, keyboard navigation |
| Notes editor | TipTap | Markdown-like editing, `[[links]]` |
| API | **FastAPI**, Pydantic, SQLAlchemy 2, Alembic | Async Python, typed, streams LLM output via SSE |
| Background jobs | **Celery** + Redis | Long-running parsing and Paper Card generation |
| PDF structure | **GROBID** (Docker image) | Sections, authors, references from scientific PDFs |
| Text and layout (bundled) | **pypdfium2** (Apache-2.0/BSD), **pdfplumber** (MIT) | Permissive licences, safe to bundle |
| OCR (bundled) | **ocrmypdf** (MPL-2.0) + **Tesseract** (Apache-2.0) | Scanned PDFs |
| Math to LaTeX (optional add-on) | **Marker** (GPL-3.0 code; check its model-weights licence) or **PyMuPDF** (AGPL-3.0) | Better equations; user installs it, so the default images stay permissively licensed |
| Chunking / RAG | LlamaIndex or plain Python | Section-aware chunks with page anchors |
| Embeddings | Ollama embedding model (e.g., `nomic-embed-text`, `bge-m3`) | Runs locally |
| Database | **PostgreSQL + pgvector** | One store for data, vectors and full-text search |
| Local LLM | **Ollama** with open-weight models (e.g., Qwen or Llama family, 7–14B, chosen in Settings) | Default; local and offline |
| Cloud LLMs | **OpenAI**, **Anthropic**, **DeepSeek** (user brings their own API key) | Higher-quality explanations when the user wants them |
| LLM abstraction | **LiteLLM** (MIT) | One interface for all four providers: streaming, retries, token counts and cost. DeepSeek uses its OpenAI-compatible API |
| Paper import | `arxiv` Python package, Crossref API | Metadata and PDF by ID or DOI |
| Testing | pytest, Playwright | API and end-to-end tests |

### 10.2 Design notes
- **Grounding:** Every answer is retrieved from paper chunks and must cite chunk IDs (page and section). Answers without a citation are rejected or labelled "general knowledge, not from the paper".
- **Deep dives:** Each "go deeper" click is one LLM call with the parent explanation, the breadcrumb path and relevant paper chunks as context. Repeated questions (KG-6) are matched by normalized term plus embedding similarity to an existing node. Explanations are cached per paper, term and reading level.
- **Local-model quality:** Prompts are short and structured (fixed sections, JSON for term lists). Heavy work (Paper Card, glossary) runs once at import in the background; interactive calls stay small so they feel fast.
- **Dive tree storage:** `dive_node(id, paper_id, profile_id, parent_id, term, level, body, citations, created_at)`; the map is a simple recursive query.
- **Apple Silicon:** Docker on macOS cannot use the Mac GPU. On a Mac, run **Ollama natively** on the host and point the containers to `host.docker.internal:11434`. On Linux with NVIDIA, the `llm` service uses the GPU through the NVIDIA Container Toolkit.
- **Provider layer:** A small `LLMRouter` in Python maps each task (LLM-2) to a provider and model through LiteLLM. Each response is checked for citations the same way whatever the provider. Embedding dimension is tied to the embedding model, so switching embedding model triggers a background re-index.
- **Configuration:** One `.env` file (ports, default provider and models, optional API keys, LAN access on/off). Settings in the UI override `.env`.
- **Upgrades:** `docker compose pull && docker compose up -d`; Alembic migrations run on API start.

## 11. Success Criteria

There is no telemetry; readIT is local. Success is measured with a local eval set and self-reported feedback stored on the machine.

| Criterion | Target |
|---|---|
| Install to first Paper Card | ≤ 15 min on recommended hardware (including model download) |
| Time to first "aha" (Paper Card viewed) | < 2 min after upload (GPU/Apple Silicon) |
| Faithfulness on eval set (20 DS/ML papers) | ≥ 90% of explanations faithful, 100% with citations |
| Comprehension self-rating ("I understand the main idea") | ≥ 80% yes in user testing |
| Explanation thumbs-down rate (local log) | < 10% |

## 12. Release Plan

| Phase | Scope |
|---|---|
| **MVP (≈ 12–14 wks)** | **Ask on the page with question trees (6.0)**, Docker Compose setup, public repo with CI and images, AI providers (Ollama, OpenAI, Anthropic, DeepSeek) with per-task model choice, upload and arXiv import, library, 3-pane reader, Paper Card, reading-level slider, term popovers, Explain-this, Ask-the-paper with citations, go-deeper explanations with Deep-Dive Map, back/forward and breadcrumbs, highlights and notes |
| **v1.1** | "Got it" marks, map pruning and export, equation and figure explainers, collections, semantic search, local profiles, backup/export |
| **v2** | More providers (Gemini, Mistral, any OpenAI-compatible server), Discover feed, quizzes, audio (local TTS such as Piper), integrations (Obsidian, Zotero), native/desktop packaging |

## 13. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Local models explain less well than large cloud models | Strong 7–14B defaults, structured prompts, strict grounding; users can switch any task to OpenAI, Anthropic or DeepSeek |
| Different providers behave differently (format, quality) | Provider-neutral prompts, structured output validation with retry, per-provider runs of the eval set in CI (when keys are available) |
| Leaked API keys | Keys only in local `.env` or encrypted in the database, masked in the UI, never logged; `.env` in `.gitignore`; secret scanning in CI |
| Unexpected cloud bills | Usage meter and monthly spending limit (LLM-8) |
| Slow on machines without a GPU | Background generation at import, streaming output, smaller default model on CPU, clear progress UI |
| AI oversimplifies or hallucinates | Mandatory citations, "technical" toggle to verify, feedback buttons, eval suite |
| Poor PDF parsing (math, 2-column layouts) | GROBID → pypdfium2/pdfplumber → OCR fallback chain, optional Marker add-on for equations; original PDF always shown side by side |
| Deep dives drift away from the paper or go in circles | Ground each node in paper chunks, reuse repeated nodes (KG-6), breadcrumb always visible |
| Heavy containers (GROBID, models) on small machines | Document minimum hardware; "lite" profile that skips GROBID and uses pypdfium2 + pdfplumber only |
| Copyleft licences (Marker GPL-3.0, PyMuPDF AGPL-3.0) | Not bundled in default images; offered as optional add-ons; CI licence scan blocks incompatible dependencies |
| Data loss | Named volumes, one-click backup/export |

## 14. Open Questions

1. ~~B2C or B2B first?~~ **Decided: individual learners first.** Team features stay in v2.
2. ~~DS/ML only or any domain?~~ **Decided: data science and ML papers only for v1.** Prompts, equation handling and evals are tuned to DS/ML (statistics, ML, deep learning, NLP, CV, data engineering). Off-topic uploads are accepted but flagged "outside our focus: explanations may be weaker".
3. ~~Shared or private concept graph?~~ **Decided: no shared graph.** The "knowledge graph" is each user's private Deep-Dive Map: a chain of ever-deeper explanations they asked for. See section 6.4.
4. ~~Pricing?~~ **Not applicable:** readIT is a local, self-hosted app.
5. ~~Mobile app for v1?~~ **Decided: web only for v1**, served locally.
6. ~~Stack?~~ **Decided: local Docker Compose app, Python backend, open-source tools only.** See section 10.
7. ~~LLM?~~ **Decided: Ollama (local, default), OpenAI, Anthropic and DeepSeek in v1.** See section 6.8.
8. ~~Distribution?~~ **Decided: published as an open-source project.** See section 6.9.
9. ~~Project licence?~~ **Decided: Apache-2.0.** Default images bundle only Apache-2.0-compatible dependencies (MIT, BSD, Apache-2.0, MPL-2.0). GPL/AGPL tools (Marker, PyMuPDF) stay optional add-ons installed by the user. The CI licence scan fails on any incompatible dependency.

---
*All open questions are decided. Technical design: [TECHNICAL_DESIGN.md](TECHNICAL_DESIGN.md).*
