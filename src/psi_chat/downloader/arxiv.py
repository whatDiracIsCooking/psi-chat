"""arXiv Atom API client for metadata lookup and PDF download."""

from __future__ import annotations

import asyncio
import defusedxml.ElementTree as ET
from pathlib import Path

import httpx

from ..config import MAX_PDF_BYTES, safe_filename
from .http_utils import download_with_limit, get_with_retry

ARXIV_API_URL = "https://export.arxiv.org/api/query"
ARXIV_PDF_URL = "https://arxiv.org/pdf"
ATOM_NS = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"

_last_request_time: float = 0


def normalize_arxiv_id(identifier: str) -> str:
    """Strip 'arxiv:' or 'arXiv:' prefix from an identifier."""
    s = identifier.strip()
    for prefix in ("arxiv:", "arXiv:"):
        if s.startswith(prefix):
            s = s[len(prefix):]
    return s


def strip_version(arxiv_id: str) -> str:
    """Remove version suffix (e.g. 'v2') from an arXiv ID."""
    if arxiv_id and arxiv_id[-1].isdigit() and "v" in arxiv_id:
        base, _, ver = arxiv_id.rpartition("v")
        if ver.isdigit():
            return base
    return arxiv_id


async def _rate_limit():
    """Enforce 3-second minimum delay between arXiv API requests."""
    global _last_request_time
    now = asyncio.get_event_loop().time()
    elapsed = now - _last_request_time
    if elapsed < 3.0:
        await asyncio.sleep(3.0 - elapsed)
    _last_request_time = asyncio.get_event_loop().time()


def _parse_entry(entry: ET.Element) -> dict:
    """Extract paper metadata from an Atom feed entry element."""
    def text(tag: str, ns: str = ATOM_NS) -> str:
        el = entry.find(f"{ns}{tag}")
        return el.text.strip() if el is not None and el.text else ""

    authors = [
        name.text.strip()
        for a in entry.findall(f"{ATOM_NS}author")
        if (name := a.find(f"{ATOM_NS}name")) is not None and name.text
    ]

    arxiv_id = ""
    id_text = text("id")
    if id_text:
        arxiv_id = id_text.rsplit("/abs/", 1)[-1]

    doi_el = entry.find(f"{ARXIV_NS}doi")
    doi = doi_el.text.strip() if doi_el is not None and doi_el.text else ""

    published = text("published")
    year = int(published[:4]) if published and len(published) >= 4 else None

    return {
        "arxiv_id": strip_version(arxiv_id),
        "title": " ".join(text("title").split()),
        "authors": authors,
        "abstract": " ".join(text("summary").split()),
        "year": year,
        "doi": doi,
        "s2_id": None,
        "provider": "arXiv",
    }


async def fetch_arxiv_metadata(arxiv_id: str) -> dict | None:
    """Fetch paper metadata from the arXiv Atom API. Returns None if not found."""
    aid = normalize_arxiv_id(arxiv_id)
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        resp = await get_with_retry(
            client, ARXIV_API_URL, _rate_limit, params={"id_list": aid}
        )
        resp.raise_for_status()

    root = ET.fromstring(resp.text)
    entries = root.findall(f"{ATOM_NS}entry")
    if not entries:
        return None

    entry = entries[0]
    id_el = entry.find(f"{ATOM_NS}id")
    if id_el is not None and "api/errors" in (id_el.text or ""):
        return None

    paper = _parse_entry(entry)
    return paper if paper["title"] else None


async def download_arxiv_pdf(arxiv_id: str, dest_dir: Path) -> Path:
    """Download a PDF from arXiv, returning the local file path."""
    aid = normalize_arxiv_id(arxiv_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    filename = safe_filename(strip_version(aid).replace("/", "_") + ".pdf")
    dest = dest_dir / filename

    if dest.exists():
        return dest

    await _rate_limit()
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        await download_with_limit(client, f"{ARXIV_PDF_URL}/{aid}", dest, MAX_PDF_BYTES)

    return dest
