"""Crossref REST API client for metadata by DOI and title search. Needs no key."""

from __future__ import annotations

import html
import re
from urllib.parse import quote

import httpx

from .http_utils import RateLimiter, get_with_retry

CROSSREF_API_URL = "https://api.crossref.org/works"
SEARCH_ROWS = 5
_FIELDS = "DOI,title,subtitle,author,editor,abstract,issued"

_TAG = re.compile(r"</?[a-zA-Z][^<>]*>")
_ABSTRACT_HEADING = re.compile(r"<jats:title>\s*(abstract|summary)\s*</jats:title>", re.IGNORECASE)
_BLOCK_TAG = re.compile(r"</?jats:(p|title|sec|list|list-item)\b[^<>]*>")

_limiter = RateLimiter(1.0)


def _plain(text: str) -> str:
    """Strip markup, e.g. '<scp>SCF</scp>'. Some publishers escape entities twice."""
    return " ".join(html.unescape(html.unescape(_TAG.sub("", text))).split())


def _author_name(author: dict) -> str:
    # The suffix ("Jr.") is left out: callers take the last word as the surname.
    parts = (author.get("given"), author.get("family"))
    return " ".join(p for p in parts if p) or author.get("name") or ""


def _parse_work(work: dict) -> dict | None:
    """Normalize a Crossref work into a flat paper metadata dict. None if it has no title."""
    main_title = _plain((work.get("title") or [""])[0] or "")
    if not main_title:
        return None
    subtitle = _plain((work.get("subtitle") or [""])[0] or "")
    title = main_title
    if subtitle and subtitle.lower() not in main_title.lower():
        title = f"{main_title}: {subtitle}"

    people = work.get("author") or work.get("editor") or []
    date_parts = (work.get("issued") or {}).get("date-parts") or [[None]]
    abstract = _ABSTRACT_HEADING.sub("", work.get("abstract") or "")
    return {
        "s2_id": None,
        "arxiv_id": "",
        "doi": work.get("DOI", ""),
        "title": title,
        "main_title": main_title,
        "authors": [name for a in people if (name := _plain(_author_name(a)))],
        "abstract": _plain(_BLOCK_TAG.sub(" ", abstract)),
        "year": date_parts[0][0] if date_parts[0] else None,
        "provider": "Crossref",
    }


async def fetch_crossref_work(doi: str) -> dict | None:
    """Fetch a paper's metadata by DOI. Returns None if Crossref does not have it."""
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        resp = await get_with_retry(
            client, f"{CROSSREF_API_URL}/{quote(doi, safe='')}", _limiter.wait
        )
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return _parse_work(resp.json()["message"])


async def search_crossref_by_title(title: str) -> list[dict]:
    """Search for a paper by title. Returns the top results, best first."""
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        resp = await get_with_retry(
            client,
            CROSSREF_API_URL,
            _limiter.wait,
            params={"query.bibliographic": title, "rows": SEARCH_ROWS, "select": _FIELDS},
        )
    resp.raise_for_status()
    works = (_parse_work(item) for item in resp.json()["message"].get("items") or [])
    return [w for w in works if w]
