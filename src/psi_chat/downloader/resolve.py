"""Unified identifier resolution and paper download orchestration."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from .arxiv import download_arxiv_pdf, normalize_arxiv_id
from .metadata import fetch_metadata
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
    """Resolve metadata and download the PDF via arXiv > Unpaywall > skip.

    If neither has a PDF, Semantic Scholar is asked whether the DOI has an arXiv version.
    """
    id_type, id_value = _parse_identifier(identifier)
    _validate_identifier(id_type, id_value)

    pdf_path: Path | None = None
    metadata = await fetch_metadata(id_type, id_value, s2_api_key)
    if not metadata or not metadata.get("title"):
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

    # Crossref does not say whether a paper is also on arXiv.
    if pdf_path is None and metadata.get("provider") == "Crossref":
        try:
            s2_data = await fetch_s2_paper(f"DOI:{metadata['doi']}", api_key=s2_api_key)
            if s2_data and s2_data["arxiv_id"]:
                pdf_path = await download_arxiv_pdf(s2_data["arxiv_id"], pdf_dir)
                metadata["arxiv_id"] = s2_data["arxiv_id"]
                metadata["s2_id"] = s2_data["s2_id"]
        except Exception as e:  # noqa: BLE001 - any failure means try the next source
            log.warning("No arXiv version found for %s: %s", metadata["doi"], e)

    if pdf_path is None:
        log.warning("No PDF source found for: %s", identifier)

    metadata["pdf_path"] = str(pdf_path) if pdf_path else None
    metadata["source"] = id_type
    return metadata
