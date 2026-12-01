"""`readit` command: serve, worker, migrate."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def migrate() -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND_DIR, check=True
    )


def serve(host: str, port: int, reload: bool) -> None:
    import uvicorn

    migrate()
    uvicorn.run("readit.main:app", host=host, port=port, reload=reload, proxy_headers=True)


def worker() -> None:
    concurrency = os.environ.get("WORKER_CONCURRENCY", "2")
    os.execvp(
        "celery",
        [
            "celery",
            "-A",
            "readit.worker.app",
            "worker",
            "--loglevel=INFO",
            f"-c{concurrency}",
            "-B",
            "-s",
            os.environ.get("CELERY_BEAT_SCHEDULE", "/data/celerybeat-schedule"),
        ],  # fmt: skip
    )


def prepare_tls() -> None:
    from readit.config import get_settings
    from readit.security.tls import prepare_ca_bundle

    settings = get_settings()
    bundle = prepare_ca_bundle(settings.extra_ca_dir, settings.data_dir)
    if bundle:
        print(f"readIT: trusting extra root certificates from {settings.extra_ca_dir}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(prog="readit")
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="Run database migrations, then the API server")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--reload", action="store_true")
    sub.add_parser("worker", help="Run the background worker")
    sub.add_parser("migrate", help="Apply database migrations")
    args = parser.parse_args()

    if args.cmd in ("serve", "worker"):
        prepare_tls()
    if args.cmd == "serve":
        serve(args.host, args.port, args.reload)
    elif args.cmd == "worker":
        worker()
    elif args.cmd == "migrate":
        migrate()


if __name__ == "__main__":
    main()
