"""Semantic Scholar Graph API client for metadata and title search."""

from __future__ import annotations

import asyncio
import logging

import httpx

log = logging.getLogger(__name__)

S2_BASE = "https://api.semanticscholar.org/graph/v1"
MAX_RETRIES = 5
PAPER_FIELDS = "paperId,externalIds,title,authors,abstract,year,citationCount,referenceCount"

_semaphore: asyncio.Semaphore | None = None


def _get_semaphore(api_key: str) -> asyncio.Semaphore:
    """Return a shared semaphore (1 slot without API key, 10 with)."""
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(10 if api_key else 1)
    return _semaphore


def _headers(api_key: str) -> dict:
    if api_key:
        return {"x-api-key": api_key}
    return {}


def _parse_paper(data: dict) -> dict:
    """Normalize an S2 API response into a flat paper metadata dict."""
    ext = data.get("externalIds") or {}
    authors = [a.get("name", "") for a in (data.get("authors") or [])]
    return {
        "s2_id": data.get("paperId", ""),
        "arxiv_id": ext.get("ArXiv", ""),
        "doi": ext.get("DOI", ""),
        "title": data.get("title", ""),
        "authors": authors,
        "abstract": data.get("abstract", ""),
        "year": data.get("year"),
        "citation_count": data.get("citationCount", 0),
        "reference_count": data.get("referenceCount", 0),
    }


async def _request_with_retry(client: httpx.AsyncClient, method: str, url: str, **kwargs) -> httpx.Response:
    """Make an HTTP request with exponential backoff on 429 responses."""
    for attempt in range(MAX_RETRIES):
        resp = await client.request(method, url, **kwargs)
        if resp.status_code == 429:
            wait = min(2 ** (attempt + 1), 30)
            log.warning("S2 rate limited (429), retrying in %ds...", wait)
            await asyncio.sleep(wait)
            continue
        return resp
    return resp


async def fetch_s2_paper(paper_id: str, api_key: str = "") -> dict | None:
    """Fetch a single paper's metadata from S2. Returns None if not found."""
    sem = _get_semaphore(api_key)
    async with sem:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await _request_with_retry(
                client, "GET",
                f"{S2_BASE}/paper/{paper_id}",
                params={"fields": PAPER_FIELDS},
                headers=_headers(api_key),
            )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        if not api_key:
            await asyncio.sleep(1.0)
    return _parse_paper(resp.json())


async def search_s2_by_title(title: str, api_key: str = "") -> dict | None:
    """Search S2 for a paper by title. Returns the best match or None."""
    sem = _get_semaphore(api_key)
    async with sem:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await _request_with_retry(
                client, "GET",
                f"{S2_BASE}/paper/search",
                params={"query": title, "fields": PAPER_FIELDS, "limit": 1},
                headers=_headers(api_key),
            )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        if not api_key:
            await asyncio.sleep(1.0)
    data = resp.json().get("data", [])
    if not data:
        return None
    return _parse_paper(data[0])
