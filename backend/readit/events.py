"""Progress events: the worker publishes on Redis, the API relays them over SSE (ING-5)."""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any, Protocol


def channel(profile_id: uuid.UUID) -> str:
    return f"readit:progress:{profile_id}"


class Publisher(Protocol):
    async def publish(self, profile_id: uuid.UUID, event: dict[str, Any]) -> None: ...


class NullPublisher:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def publish(self, profile_id: uuid.UUID, event: dict[str, Any]) -> None:
        self.events.append(event)


class RedisPublisher:
    def __init__(self, url: str):
        import redis.asyncio as redis

        self._redis = redis.from_url(url)

    async def publish(self, profile_id: uuid.UUID, event: dict[str, Any]) -> None:
        # Progress is best effort; the job table is the source of truth.
        with contextlib.suppress(Exception):
            await self._redis.publish(channel(profile_id), json.dumps(event, default=str))

    async def close(self) -> None:
        await self._redis.aclose()


async def subscribe(url: str, profile_id: uuid.UUID) -> AsyncIterator[dict[str, Any]]:
    import redis.asyncio as redis

    client = redis.from_url(url)
    pubsub = client.pubsub()
    await pubsub.subscribe(channel(profile_id))
    try:
        async for message in pubsub.listen():
            if message.get("type") == "message":
                yield json.loads(message["data"])
    finally:
        await pubsub.unsubscribe()
        await pubsub.aclose()
        await client.aclose()
