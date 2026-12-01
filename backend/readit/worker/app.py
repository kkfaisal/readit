"""Celery app for background jobs. Ingestion tasks arrive in milestone 2."""

from __future__ import annotations

from celery import Celery

from readit.config import get_settings

_settings = get_settings()

app = Celery("readit", broker=_settings.redis_url, backend=_settings.redis_url)
app.conf.update(
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    result_expires=3600,
    include=["readit.worker.tasks"],
    # The worker also runs the scheduler (celery -B). Every hour it checks whether the
    # Discover feed is due (interval set in Discover settings, 6 hours by default).
    beat_schedule={
        "discover-tick": {
            "task": "readit.discover_refresh",
            "schedule": 3600.0,
            "kwargs": {"force": False},
        }
    },
)


@app.task(name="readit.ping")  # type: ignore[untyped-decorator]
def ping() -> str:
    """Used by health checks and tests to confirm the worker is alive."""
    return "pong"
