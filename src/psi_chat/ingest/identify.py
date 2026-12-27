"""Work out which paper a PDF is: content hash, printed identifiers, title checks."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf

FRONT_PAGES = 2

# The stamp arXiv prints on page 1, e.g. "arXiv:2301.00774v3 [cs.LG] 2 Jan 2023".
# Requiring the version and category keeps out arXiv papers that are merely cited.
_ARXIV_STAMP = re.compile(
    r"arXiv:\s*((?:[a-z-]+(?:\.[A-Z]{2})?/\d{7})|(?:\d{4}\.\d{4,5}))v\d+\s*\[", re.IGNORECASE
)
_DOI = re.compile(r"\b10\.\d{4,9}/[^\s\"<>\x00-\x1f]+")
# Left in by LaTeX templates when the author has no DOI yet.
_PLACEHOLDER_DOI = re.compile(r"tobeassigned|x{4,}|n{4,}|10\.1145/1122445", re.IGNORECASE)

_SUPPLEMENT_TITLE = re.compile(r"^\W*(supporting|supplement(al|ary)?)\b", re.IGNORECASE)
_SUPPLEMENT_STEM = re.compile(
    # "si" counts only at the end, since it is also silicon: "defects-in-si-nanocrystals".
    r"(^|[_\-\s])(si([_\-\s]?\d+)*$"
    r"|(suppl?|supplement(al|ary)?|supporting[_\-\s]info\w*)([_\-\s\d]|$))",
    re.IGNORECASE,
)


def file_sha256(path: Path) -> str:
    """SHA-256 of a file's contents, as hex."""
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def front_pages(pdf_path: Path) -> list[str]:
    """Embedded text of the first pages, or [] if the PDF cannot be read."""
    try:
        with pymupdf.open(str(pdf_path)) as doc:
            return [doc[i].get_text("text") for i in range(min(FRONT_PAGES, doc.page_count))]
    except (RuntimeError, ValueError, OSError):
        return []


def _clean_doi(doi: str) -> str:
    """Drop sentence punctuation and unbalanced brackets picked up after a DOI."""
    while doi:
        last = doi[-1]
        opener = {")": "(", "]": "[", "}": "{"}.get(last)
        if last in ".,;:'" or (opener and doi.count(last) > doi.count(opener)):
            doi = doi[:-1]
        else:
            break
    return doi


def find_identifiers(pages: list[str]) -> dict[str, str]:
    """Find the paper's own arXiv ID or DOI in its front pages.

    Returns {"arxiv_id": ..., "doi": ...} with "" for anything not found. A preprint's
    arXiv stamp wins over any DOI. A page showing several different DOIs is ambiguous,
    so none of them is used.
    """
    found = {"arxiv_id": "", "doi": ""}
    if pages and (stamp := _ARXIV_STAMP.search(pages[0])):
        found["arxiv_id"] = stamp.group(1)
        return found

    for page in pages:
        dois = {}
        for raw in _DOI.findall(page):
            doi = _clean_doi(raw)
            if not _PLACEHOLDER_DOI.search(doi):
                dois.setdefault(doi.lower(), doi)
        if dois:
            if len(dois) == 1:
                found["doi"] = next(iter(dois.values()))
            break
    return found


def _compact(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).lower()
    return "".join(c for c in text if c.isalnum())


def title_matches(title: str, pdf_title: str, pages: list[str]) -> bool:
    """Whether `title` names this PDF: printed in its front pages, or near its own title."""
    wanted = _compact(title or "")
    if not wanted:
        return False
    if len(wanted) >= 10 and wanted in _compact("".join(pages)):
        return True
    return SequenceMatcher(None, wanted, _compact(pdf_title), autojunk=False).ratio() >= 0.9


def author_matches(authors: list[str], pages: list[str]) -> bool:
    """Whether any author's last name is printed in the PDF's front pages."""
    text = _compact("".join(pages))
    names = (_compact(a.split()[-1]) for a in authors if a.split())
    return any(name and name in text for name in names)


def is_supplement(title: str, stem: str) -> bool:
    """Whether a PDF is supporting information rather than the paper itself."""
    return bool(_SUPPLEMENT_TITLE.search(title) or _SUPPLEMENT_STEM.search(stem))
