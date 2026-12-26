"""Unpaywall API client for open-access PDF lookup by DOI."""

from __future__ import annotations

from pathlib import Path

import httpx

from ..config import MAX_PDF_BYTES, safe_filename
from .http_utils import download_with_limit

UNPAYWALL_BASE = "https://api.unpaywall.org/v2"


async def find_open_access_pdf(doi: str, email: str) -> str | None:
    """Query Unpaywall for an open-access PDF URL. Returns None if unavailable."""
    if not email:
        return None
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(f"{UNPAYWALL_BASE}/{doi}", params={"email": email})
    if resp.status_code == 404:
        return None
    resp.raise_for_status()

    data = resp.json()
    oa = data.get("best_oa_location") or {}
    return oa.get("url_for_pdf") or oa.get("url")


async def download_unpaywall_pdf(
    doi: str, email: str, dest_dir: Path
) -> Path | None:
    """Download an open-access PDF via Unpaywall, returning the local path."""
    url = await find_open_access_pdf(doi, email)
    if not url:
        return None

    dest_dir.mkdir(parents=True, exist_ok=True)
    filename = safe_filename(doi.replace("/", "_") + ".pdf")
    dest = dest_dir / filename

    if dest.exists():
        return dest

    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        await download_with_limit(client, url, dest, MAX_PDF_BYTES)

    return dest
