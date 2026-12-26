"""Citation graph hydration via Semantic Scholar API."""

from __future__ import annotations

import json
import logging
import sqlite3

from ..downloader.semantic_scholar import fetch_s2_citations, fetch_s2_references

log = logging.getLogger(__name__)


def _upsert_stub(conn: sqlite3.Connection, paper: dict) -> int | None:
    """Insert a minimal paper record if not already present; return its ID."""
    if not paper.get("s2_id"):
        return None

    existing = conn.execute(
        "SELECT id FROM papers WHERE s2_id = ?", (paper["s2_id"],)
    ).fetchone()
    if existing:
        return existing["id"]

    authors_json = json.dumps(paper.get("authors", []))
    conn.execute(
        "INSERT INTO papers (s2_id, arxiv_id, doi, title, authors, year, source) "
        "VALUES (?, ?, ?, ?, ?, ?, 'stub')",
        (
            paper["s2_id"],
            paper.get("arxiv_id", ""),
            paper.get("doi", ""),
            paper.get("title", "Unknown"),
            authors_json,
            paper.get("year"),
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT id FROM papers WHERE s2_id = ?", (paper["s2_id"],)
    ).fetchone()
    return row["id"] if row else None


def _add_edge(conn: sqlite3.Connection, citing_id: int, cited_id: int):
    """Insert a citation edge, ignoring duplicates."""
    try:
        conn.execute(
            "INSERT OR IGNORE INTO citations (citing_paper_id, cited_paper_id) VALUES (?, ?)",
            (citing_id, cited_id),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        pass


async def hydrate_citations(
    conn: sqlite3.Connection,
    paper_id: int,
    s2_api_key: str = "",
    depth: int = 1,
) -> dict:
    """BFS-fetch citations and references from S2, upserting stubs and edges."""
    paper = conn.execute(
        "SELECT id, s2_id FROM papers WHERE id = ?", (paper_id,)
    ).fetchone()
    if not paper or not paper["s2_id"]:
        log.warning("Paper %d has no S2 ID, cannot hydrate citations", paper_id)
        return {"citations_added": 0, "references_added": 0, "papers_discovered": 0}

    stats = {"citations_added": 0, "references_added": 0, "papers_discovered": 0}
    to_process = [(paper_id, paper["s2_id"], 0)]
    processed = set()

    while to_process:
        pid, s2_id, current_depth = to_process.pop(0)
        if pid in processed or current_depth >= depth:
            continue
        processed.add(pid)

        citing_papers = await fetch_s2_citations(s2_id, api_key=s2_api_key)
        for cp in citing_papers:
            stub_id = _upsert_stub(conn, cp)
            if stub_id:
                _add_edge(conn, stub_id, pid)
                stats["citations_added"] += 1
                if stub_id not in processed:
                    stats["papers_discovered"] += 1
                    if current_depth + 1 < depth:
                        to_process.append((stub_id, cp["s2_id"], current_depth + 1))

        referenced_papers = await fetch_s2_references(s2_id, api_key=s2_api_key)
        for rp in referenced_papers:
            stub_id = _upsert_stub(conn, rp)
            if stub_id:
                _add_edge(conn, pid, stub_id)
                stats["references_added"] += 1
                if stub_id not in processed:
                    stats["papers_discovered"] += 1
                    if current_depth + 1 < depth:
                        to_process.append((stub_id, rp["s2_id"], current_depth + 1))

    return stats


async def hydrate_all_pending(
    conn: sqlite3.Connection, s2_api_key: str = ""
) -> dict:
    """Hydrate citations for all papers that have no citation edges yet."""
    rows = conn.execute(
        "SELECT id, s2_id FROM papers WHERE s2_id IS NOT NULL AND s2_id != '' "
        "AND id NOT IN (SELECT DISTINCT citing_paper_id FROM citations) "
        "AND id NOT IN (SELECT DISTINCT cited_paper_id FROM citations)"
    ).fetchall()

    total = {"citations_added": 0, "references_added": 0, "papers_discovered": 0}
    for row in rows:
        stats = await hydrate_citations(conn, row["id"], s2_api_key=s2_api_key)
        for k in total:
            total[k] += stats[k]
        log.info("Hydrated paper %d: %s", row["id"], stats)

    return total
