"""Unified identifier resolution and paper download orchestration."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from .arxiv import download_arxiv_pdf, fetch_arxiv_metadata, normalize_arxiv_id
from .semantic_scholar import fetch_s2_paper
from .unpaywall import download_unpaywall_pdf

log = logging.getLogger(__name__)

_ARXIV_RE = re.compile(r"^\d{4}\.\d{4,5}(v\d+)?$")
_ARXIV_LEGACY_RE = re.compile(r"^[a-z-]+/\d{7}(v\d+)?$")
_DOI_RE = re.compile(r"^10\.\d{4,}/\S+$")
_S2_RE = re.compile(r"^[a-fA-F0-9]{1,64}$")
_MAX_IDENTIFIER_LEN = 256


def _parse_identifier(identifier: str) -> tuple[str, str]:
    """Parse an identifier string into (type, value) where type is 'arxiv', 'doi', or 's2'."""
    s = identifier.strip()
    lower = s.lower()

    if lower.startswith("arxiv:"):
        return "arxiv", normalize_arxiv_id(s)
    if lower.startswith("doi:"):
        return "doi", s[4:].strip()
    if lower.startswith("s2:"):
        return "s2", s[3:].strip()
    if "/" in s and not s.startswith("http"):
        if s[:3] == "10.":
            return "doi", s
    return "arxiv", normalize_arxiv_id(s)


def _validate_identifier(id_type: str, id_value: str) -> None:
    """Validate a parsed identifier, raising ValueError if malformed."""
    if len(id_value) > _MAX_IDENTIFIER_LEN:
        raise ValueError(f"Identifier too long ({len(id_value)} chars, max {_MAX_IDENTIFIER_LEN})")
    if "\x00" in id_value or any(ord(c) < 32 for c in id_value):
        raise ValueError("Identifier contains null bytes or control characters")

    if id_type == "arxiv":
        if not (_ARXIV_RE.match(id_value) or _ARXIV_LEGACY_RE.match(id_value)):
            raise ValueError(f"Invalid arXiv ID format: {id_value!r}")
    elif id_type == "doi":
        if not _DOI_RE.match(id_value):
            raise ValueError(f"Invalid DOI format: {id_value!r}")
    elif id_type == "s2":
        if not _S2_RE.match(id_value):
            raise ValueError(f"Invalid Semantic Scholar ID format: {id_value!r}")


async def resolve_and_download(
    identifier: str,
    pdf_dir: Path,
    s2_api_key: str = "",
    unpaywall_email: str = "",
) -> dict:
    """Resolve metadata via S2/arXiv and download PDF via arXiv > Unpaywall > skip."""
    id_type, id_value = _parse_identifier(identifier)
    _validate_identifier(id_type, id_value)

    metadata: dict = {}
    pdf_path: Path | None = None

    if id_type == "arxiv":
        s2_key = f"arxiv:{id_value}"
    elif id_type == "doi":
        s2_key = f"DOI:{id_value}"
    else:
        s2_key = id_value

    try:
        s2_data = await fetch_s2_paper(s2_key, api_key=s2_api_key)
    except Exception as e:
        log.warning("Semantic Scholar lookup failed for %s: %s", s2_key, e)
        s2_data = None

    if s2_data:
        metadata = s2_data
    elif id_type == "arxiv":
        metadata = await fetch_arxiv_metadata(id_value)
        metadata["s2_id"] = None

    if not metadata.get("title"):
        raise ValueError(f"Could not resolve metadata for: {identifier}")

    if id_type == "arxiv" or metadata.get("arxiv_id"):
        arxiv_id = metadata.get("arxiv_id") or id_value
        try:
            pdf_path = await download_arxiv_pdf(arxiv_id, pdf_dir)
        except Exception as e:
            log.warning("arXiv PDF download failed for %s: %s", arxiv_id, e)

    if pdf_path is None and metadata.get("doi") and unpaywall_email:
        try:
            pdf_path = await download_unpaywall_pdf(
                metadata["doi"], unpaywall_email, pdf_dir
            )
        except Exception as e:
            log.warning("Unpaywall download failed for %s: %s", metadata["doi"], e)

    if pdf_path is None:
        log.warning("No PDF source found for: %s", identifier)

    metadata["pdf_path"] = str(pdf_path) if pdf_path else None
    metadata["source"] = id_type
    return metadata
