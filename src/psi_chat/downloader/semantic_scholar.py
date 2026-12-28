"""Semantic Scholar Graph API client for metadata and title search."""

from __future__ import annotations

import httpx

from .http_utils import RateLimiter, get_with_retry

S2_BASE = "https://api.semanticscholar.org/graph/v1"
PAPER_FIELDS = "paperId,externalIds,title,authors,abstract,year,citationCount,referenceCount"

# The limit for a new API key. Without one, all keyless users share a common limit.
_limiter = RateLimiter(1.0)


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
        "provider": "Semantic Scholar",
    }


async def _get(path: str, api_key: str, **params) -> dict | None:
    """GET an S2 endpoint as JSON. Returns None on 404."""
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await get_with_retry(
            client,
            f"{S2_BASE}/{path}",
            _limiter.wait,
            params={"fields": PAPER_FIELDS, **params},
            headers=_headers(api_key),
        )
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


async def fetch_s2_paper(paper_id: str, api_key: str = "") -> dict | None:
    """Fetch a single paper's metadata from S2. Returns None if not found."""
    data = await _get(f"paper/{paper_id}", api_key)
    return _parse_paper(data) if data else None


async def search_s2_by_title(title: str, api_key: str = "") -> dict | None:
    """Search S2 for a paper by title. Returns the best match or None."""
    data = await _get("paper/search", api_key, query=title, limit=1)
    results = (data or {}).get("data") or []
    return _parse_paper(results[0]) if results else None
