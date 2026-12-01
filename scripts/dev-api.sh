#!/usr/bin/env bash
# Run the API without Docker for quick UI work: SQLite database in .dev/, no Redis needed.
# Health will show Redis as "down"; that is expected in this mode.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$ROOT/.dev"
export READIT_DATA_DIR="$ROOT/.dev"
export DATABASE_URL="sqlite+aiosqlite:///$ROOT/.dev/readit.db"
export REDIS_URL="${REDIS_URL:-redis://127.0.0.1:6379/0}"
export OLLAMA_BASE_URL="${OLLAMA_BASE_URL:-http://127.0.0.1:11434}"
cd "$ROOT/backend"
exec uv run readit serve --host 127.0.0.1 --port 8000 --reload
