"""Shared HTTP download utilities with safety limits."""

from __future__ import annotations

from pathlib import Path

import httpx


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
