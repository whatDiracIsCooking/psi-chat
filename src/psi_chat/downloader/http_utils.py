"""Shared HTTP utilities: rate limiting, retries, and size-limited downloads."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5


class RateLimiter:
    """Space out requests to one API, also across separate asyncio.run() calls."""

    def __init__(self, interval: float):
        self.interval = interval
        self._next = 0.0

    async def wait(self) -> None:
        now = time.monotonic()
        slot = max(now, self._next)
        self._next = slot + self.interval
        if slot > now:
            await asyncio.sleep(slot - now)


async def get_with_retry(
    client: httpx.AsyncClient, url: str, wait_turn: Callable[[], Awaitable[None]], **kwargs
) -> httpx.Response:
    """GET a URL, backing off exponentially while the server answers 429 or 503."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        await wait_turn()
        resp = await client.get(url, **kwargs)
        if resp.status_code not in (429, 503) or attempt == MAX_ATTEMPTS:
            break
        delay = 2**attempt
        log.warning(
            "%s is busy (%d), retrying in %ds...", resp.url.host, resp.status_code, delay
        )
        await asyncio.sleep(delay)
    return resp


async def download_with_limit(
    client: httpx.AsyncClient, url: str, dest: Path, max_bytes: int
) -> Path:
    """Stream-download a URL to dest, aborting if the response exceeds max_bytes."""
    async with client.stream("GET", url) as resp:
        resp.raise_for_status()
        size = 0
        with open(dest, "wb") as f:
            async for chunk in resp.aiter_bytes(8192):
                size += len(chunk)
                if size > max_bytes:
                    f.close()
                    dest.unlink(missing_ok=True)
                    raise ValueError(
                        f"Download exceeds {max_bytes // 1_000_000} MB limit"
                    )
                f.write(chunk)
    return dest
