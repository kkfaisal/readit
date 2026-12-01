"""Polite HTTP for the Discover feed.

- Identifies itself ("readIT/<version> (open-source paper reader)"), no personal data.
- Uses the trusted CA bundle (company networks).
- Waits between requests to the same host.
- Checks robots.txt before reading web pages (not needed for documented public APIs).
"""

from __future__ import annotations

import asyncio
import time
import urllib.robotparser
from urllib.parse import urlparse

import httpx

from readit.security.tls import ssl_context
from readit.services.ingest.sources import USER_AGENT, check_public_url

MIN_INTERVAL = {"export.arxiv.org": 3.0}  # arXiv asks for one request every 3 seconds
DEFAULT_INTERVAL = 1.0


class FetchError(RuntimeError):
    pass


class PoliteClient:
    def __init__(self, timeout: float = 30):
        self._client = httpx.AsyncClient(
            timeout=timeout,
            verify=ssl_context(),
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> PoliteClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    async def _wait_turn(self, host: str) -> None:
        async with self._lock:
            gap = MIN_INTERVAL.get(host, DEFAULT_INTERVAL)
            wait = self._last.get(host, 0) + gap - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last[host] = time.monotonic()

    async def allowed(self, url: str) -> bool:
        """robots.txt check for web pages. Missing or unreadable robots.txt means allowed."""
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots:
            lines: list[str] | None = []
            try:
                resp = await self._client.get(f"{origin}/robots.txt", timeout=10)
                if resp.status_code == 200:
                    lines = resp.text.splitlines()
                elif resp.status_code in (401, 403):
                    lines = None  # the site blocks robots.txt itself: treat as disallowed
            except httpx.HTTPError:
                pass  # unreachable robots.txt: allowed
            parser: urllib.robotparser.RobotFileParser | None = None
            if lines is not None:
                parser = urllib.robotparser.RobotFileParser()
                parser.parse(lines)
            self._robots[origin] = parser
        parser = self._robots[origin]
        return parser is not None and parser.can_fetch(USER_AGENT, url)

    async def get(
        self, url: str, *, params: dict[str, str] | None = None, check_robots: bool = False
    ) -> httpx.Response:
        try:
            check_public_url(url)
        except ValueError as exc:
            raise FetchError(str(exc)) from exc
        if check_robots and not await self.allowed(url):
            raise FetchError(f"robots.txt does not allow reading {url}")
        await self._wait_turn(urlparse(url).netloc)
        try:
            resp = await self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise FetchError(
                f"Could not reach {urlparse(url).netloc} ({type(exc).__name__})"
            ) from exc
        if resp.status_code >= 400:
            raise FetchError(f"{urlparse(url).netloc} returned HTTP {resp.status_code}")
        return resp
