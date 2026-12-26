"""Export paper metadata to BibTeX and other formats."""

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
        if key in seen_keys:
            seen_keys[key] += 1
            key = f"{key}{chr(96 + seen_keys[key])}"
        else:
            seen_keys[key] = 1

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


def to_dot(nodes: list[dict], edges: list[dict]) -> str:
    """Convert citation graph nodes and edges to Graphviz DOT format."""
    lines = ["digraph citations {", "  node [shape=box];"]

    for node in nodes:
        title = (node.get("title") or "?").replace('"', '\\"')
        if len(title) > 60:
            title = title[:57] + "..."
        year = node.get("year") or "?"
        lines.append(f'  {node["id"]} [label="{title} ({year})"];')

    for edge in edges:
        lines.append(f"  {edge['from']} -> {edge['to']};")

    lines.append("}")
    return "\n".join(lines) + "\n"
