# readIT

**Read and understand data science papers, even if you are not technical.**

readIT turns a data science or machine learning paper into something you can explore: a plain-language
Paper Card, click-any-term explanations, and **go deeper** links that let you follow one idea into the
next and find your way back. It runs on your own computer with Docker, uses local AI models by default
(Ollama), and can also use OpenAI, Anthropic or DeepSeek with your own API key.

> **Status: early development (v0.1.0.dev0).** The foundation is in place: Docker stack, settings for
> the four AI providers, per-task model choice, usage and budget. Paper upload and reading come next.
> See [REQUIREMENTS.md](REQUIREMENTS.md) and [TECHNICAL_DESIGN.md](TECHNICAL_DESIGN.md).

## Quick start

Requirements: Docker with Compose v2, 16 GB RAM recommended.

```bash
git clone https://github.com/kkfaisal/readit.git && cd readit
cp .env.example .env          # optional: edit settings
docker compose up -d --build
```

Open **http://localhost:8080**. The **Status** page shows what is running; **Settings** is where you
connect AI providers.

### Local models with Ollama

| Your machine | What to do |
|---|---|
| **macOS** (Apple Silicon) | Install [Ollama](https://ollama.com) natively (Docker on macOS cannot use the Mac GPU). Keep `OLLAMA_BASE_URL=http://host.docker.internal:11434` |
| **Linux / Windows (WSL2)** | Use the bundled container: set `OLLAMA_BASE_URL=http://ollama:11434` in `.env`, then `docker compose --profile ollama up -d` |
| **Linux + NVIDIA GPU** | `docker compose -f docker-compose.yml -f docker-compose.gpu.yml --profile ollama up -d` |
| **Cloud models only** | Skip Ollama; add a key in Settings and pick cloud models for each task. Embeddings then need OpenAI |

Pull the default models (or choose others in Settings):

```bash
ollama pull llama3.2:3b && ollama pull qwen2.5:7b && ollama pull nomic-embed-text
```

### Cloud providers

Add a key in **Settings → AI providers** (or in `.env`). Keys are stored only on your machine, encrypted,
and never logged. When a task uses a cloud provider, the text needed for that request is sent to that
provider. Set a monthly spending limit under **Usage**.

| Provider | Chat | Embeddings |
|---|---|---|
| Ollama (local, default) | ✓ | ✓ |
| OpenAI | ✓ | ✓ |
| Anthropic | ✓ | — |
| DeepSeek | ✓ | — |

## Discover new papers

The **Discover** page lists new data science and AI papers every few hours from arXiv, research
organisations (via OpenAlex: Google, Google DeepMind, NVIDIA, Anthropic, OpenAI, Meta, Microsoft, Apple),
Hugging Face trending papers, and company research blogs. Only titles, authors and abstracts are
collected; a PDF is downloaded when you click **Add to library**. Websites' `robots.txt` rules are
respected. Edit the organisations and feeds under **Discover → Sources**. Optionally set
`OPENALEX_API_KEY` (free) for a larger OpenAlex daily budget.

## Company networks (Zscaler and similar)

If **Test connection** for OpenAI, Anthropic or DeepSeek says the connection was "blocked by a
certificate readIT does not trust", your network inspects HTTPS. Your computer trusts the company
certificate, but the Docker containers do not. Copy the company root certificate into
[`certs/`](certs/README.md) and run `docker compose restart api worker`.

## Privacy

- Listens on `127.0.0.1` only by default.
- No telemetry.
- With Ollama only, nothing leaves your computer except arXiv/DOI imports. Set `OFFLINE_MODE=true` to
  block all cloud providers.

## Development

```bash
# Backend (Python 3.12, uv)
cd backend && uv sync && uv run pytest
uv run ruff check . && uv run mypy readit

# Frontend (Node 22)
cd frontend && npm ci && npm run dev     # http://localhost:5173, proxies /api to :8000

# API without Docker (SQLite, for quick UI work)
./scripts/dev-api.sh
```

Project layout, architecture and the roadmap are in [TECHNICAL_DESIGN.md](TECHNICAL_DESIGN.md).
See [CONTRIBUTING.md](CONTRIBUTING.md) to get involved.

## Licence

[Apache-2.0](LICENSE). The default Docker images bundle only Apache-2.0-compatible dependencies.
