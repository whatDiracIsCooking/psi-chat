"""Export paper metadata to BibTeX."""

from __future__ import annotations

import re
import unicodedata


def _make_cite_key(paper: dict) -> str:
    """Generate a BibTeX citation key from first author's last name + year."""
    authors = paper.get("authors", [])
    if isinstance(authors, str):
        authors = [authors]

    last_name = "unknown"
    if authors:
        name = authors[0]
        parts = name.split()
        if parts:
            last_name = parts[-1]

    last_name = unicodedata.normalize("NFKD", last_name)
    last_name = re.sub(r"[^a-zA-Z]", "", last_name).lower() or "unknown"

    year = paper.get("year") or "nd"
    return f"{last_name}{year}"


def _key_suffix(n: int) -> str:
    """Suffix for the nth paper sharing a key: "", "b", ..., "z", "aa", "ab", ..."""
    if n == 1:
        return ""
    letters = ""
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(ord("a") + rem) + letters
    return letters


def _escape_bibtex(value: str) -> str:
    """Escape special BibTeX characters."""
    for ch in ("&", "%", "#", "_"):
        value = value.replace(ch, f"\\{ch}")
    return value


def to_bibtex(papers: list[dict]) -> str:
    """Convert a list of paper dicts to a BibTeX string."""
    seen_keys: dict[str, int] = {}
    entries = []

    for paper in papers:
        key = _make_cite_key(paper)
        seen_keys[key] = seen_keys.get(key, 0) + 1
        key += _key_suffix(seen_keys[key])

        entry_type = "article" if paper.get("doi") else "misc"
        lines = [f"@{entry_type}{{{key},"]

        title = paper.get("title", "")
        if title:
            lines.append(f"  title = {{{_escape_bibtex(title)}}},")

        authors = paper.get("authors", [])
        if isinstance(authors, str):
            authors = [authors]
        if authors:
            lines.append(f"  author = {{{_escape_bibtex(' and '.join(authors))}}},")

        year = paper.get("year")
        if year:
            lines.append(f"  year = {{{year}}},")

        doi = paper.get("doi")
        if doi:
            lines.append(f"  doi = {{{doi}}},")

        arxiv_id = paper.get("arxiv_id")
        if arxiv_id:
            lines.append(f"  eprint = {{{arxiv_id}}},")
            lines.append("  archiveprefix = {arXiv},")

        abstract = paper.get("abstract")
        if abstract:
            lines.append(f"  abstract = {{{_escape_bibtex(abstract)}}},")

        lines.append("}")
        entries.append("\n".join(lines))

    return "\n\n".join(entries) + "\n" if entries else ""
