"""Read queries for paper lookup, listing, citation graph traversal, tags, and FTS5 search."""

from __future__ import annotations

import json
import re
import sqlite3


def _row_to_dict(row: sqlite3.Row | None) -> dict | None:
    """Convert a sqlite3.Row to a dict, JSON-parsing the authors field."""
    if row is None:
        return None
    d = dict(row)
    if "authors" in d and isinstance(d["authors"], str):
        try:
            d["authors"] = json.loads(d["authors"])
        except (json.JSONDecodeError, TypeError):
            pass
    return d


def get_paper(conn: sqlite3.Connection, paper_id: int) -> dict | None:
    """Fetch a single paper by its integer ID."""
    row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    return _row_to_dict(row)


def find_paper(
    conn: sqlite3.Connection,
    *,
    arxiv_id: str | None = None,
    doi: str | None = None,
    s2_id: str | None = None,
    title_search: str | None = None,
) -> list[dict]:
    """Search for papers matching any combination of identifiers or title substring."""
    conditions = []
    params: list = []

    if arxiv_id:
        conditions.append("arxiv_id = ?")
        params.append(arxiv_id)
    if doi:
        conditions.append("doi = ?")
        params.append(doi)
    if s2_id:
        conditions.append("s2_id = ?")
        params.append(s2_id)
    if title_search:
        conditions.append("title LIKE ?")
        params.append(f"%{title_search}%")

    if not conditions:
        return []

    query = "SELECT * FROM papers WHERE " + " AND ".join(conditions)
    rows = conn.execute(query, params).fetchall()
    return [_row_to_dict(r) for r in rows]


def list_papers(
    conn: sqlite3.Connection,
    year: int | None = None,
    ingested: bool | None = None,
    tag: str | None = None,
    limit: int = 100,
) -> list[dict]:
    """List papers with optional year, ingestion status, and tag filters."""
    conditions = []
    params: list = []

    if year is not None:
        conditions.append("p.year = ?")
        params.append(year)
    if ingested is not None:
        conditions.append("p.ingested = ?")
        params.append(1 if ingested else 0)
    if tag is not None:
        conditions.append("EXISTS (SELECT 1 FROM tags t WHERE t.paper_id = p.id AND t.tag = ?)")
        params.append(tag)

    query = "SELECT p.* FROM papers p"
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY p.added_at DESC LIMIT ?"
    params.append(limit)

    rows = conn.execute(query, params).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_citations(conn: sqlite3.Connection, paper_id: int) -> list[dict]:
    """Return papers that cite the given paper (incoming citations)."""
    rows = conn.execute(
        "SELECT p.* FROM papers p "
        "JOIN citations c ON p.id = c.citing_paper_id "
        "WHERE c.cited_paper_id = ?",
        (paper_id,),
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_references(conn: sqlite3.Connection, paper_id: int) -> list[dict]:
    """Return papers that the given paper cites (outgoing references)."""
    rows = conn.execute(
        "SELECT p.* FROM papers p "
        "JOIN citations c ON p.id = c.cited_paper_id "
        "WHERE c.citing_paper_id = ?",
        (paper_id,),
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_citation_graph(
    conn: sqlite3.Connection, paper_id: int, depth: int = 1
) -> dict:
    """BFS-expand the citation graph around a paper to the given depth."""
    center = get_paper(conn, paper_id)
    if not center:
        return {"center": None, "nodes": [], "edges": []}

    visited = {paper_id}
    nodes = [center]
    edges = []
    frontier = [paper_id]

    for _ in range(depth):
        next_frontier = []
        for pid in frontier:
            for citing in get_citations(conn, pid):
                edges.append({"from": citing["id"], "to": pid})
                if citing["id"] not in visited:
                    visited.add(citing["id"])
                    nodes.append(citing)
                    next_frontier.append(citing["id"])
            for ref in get_references(conn, pid):
                edges.append({"from": pid, "to": ref["id"]})
                if ref["id"] not in visited:
                    visited.add(ref["id"])
                    nodes.append(ref)
                    next_frontier.append(ref["id"])
        frontier = next_frontier

    return {"center": center, "nodes": nodes, "edges": edges}


def get_common_references(
    conn: sqlite3.Connection, paper_id_a: int, paper_id_b: int
) -> list[dict]:
    """Find papers cited by both paper A and paper B."""
    rows = conn.execute(
        "SELECT p.* FROM papers p "
        "WHERE p.id IN ("
        "  SELECT c1.cited_paper_id FROM citations c1 "
        "  WHERE c1.citing_paper_id = ? "
        "  INTERSECT "
        "  SELECT c2.cited_paper_id FROM citations c2 "
        "  WHERE c2.citing_paper_id = ?"
        ")",
        (paper_id_a, paper_id_b),
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_most_cited(conn: sqlite3.Connection, limit: int = 10) -> list[dict]:
    """Return the most-cited papers in the local graph, ranked by citation count."""
    rows = conn.execute(
        "SELECT p.*, COUNT(c.citing_paper_id) as local_citation_count "
        "FROM papers p "
        "JOIN citations c ON p.id = c.cited_paper_id "
        "GROUP BY p.id "
        "ORDER BY local_citation_count DESC "
        "LIMIT ?",
        (limit,),
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def add_tag(conn: sqlite3.Connection, paper_id: int, tag: str) -> None:
    """Add a tag to a paper. No-op if already tagged."""
    conn.execute(
        "INSERT OR IGNORE INTO tags (paper_id, tag) VALUES (?, ?)",
        (paper_id, tag),
    )
    conn.commit()


def remove_tag(conn: sqlite3.Connection, paper_id: int, tag: str) -> bool:
    """Remove a tag from a paper. Returns True if a tag was actually removed."""
    cursor = conn.execute(
        "DELETE FROM tags WHERE paper_id = ? AND tag = ?",
        (paper_id, tag),
    )
    conn.commit()
    return cursor.rowcount > 0


def get_tags(conn: sqlite3.Connection, paper_id: int) -> list[str]:
    """Return all tags for a paper, sorted alphabetically."""
    rows = conn.execute(
        "SELECT tag FROM tags WHERE paper_id = ? ORDER BY tag",
        (paper_id,),
    ).fetchall()
    return [r["tag"] for r in rows]


def _quote_fts_terms(query: str, keep_operators: bool) -> str:
    """Quote the terms of a query so FTS5 reads punctuation as text, not syntax.

    Existing "quoted phrases" stay together. With keep_operators, plain words,
    AND/OR/NOT and prefix* terms are left as they are.
    """
    terms = []
    for term in re.findall(r'"[^"]*"|[^\s"]+', query):
        text = term.strip('"')
        if not any(c.isalnum() for c in text):
            continue
        if keep_operators and not term.startswith('"') and re.fullmatch(r"\w+\*?", term):
            terms.append(term)
        else:
            terms.append(f'"{text}"')
    return " ".join(terms)


def search_fulltext(
    conn: sqlite3.Connection, query: str, limit: int = 20
) -> list[dict]:
    """Full-text search over ingested paper text using FTS5.

    Valid FTS5 queries run unchanged. If FTS5 rejects the query (for example
    Hartree-Fock, which it parses as a column filter), retry with terms quoted.
    """
    sql = (
        "SELECT p.*, snippet(papers_fts, 0, '>>>', '<<<', '...', 40) AS snippet "
        "FROM papers_fts f JOIN papers p ON p.id = f.rowid "
        "WHERE papers_fts MATCH ? ORDER BY rank LIMIT ?"
    )
    try:
        rows = conn.execute(sql, (query, limit)).fetchall()
    except sqlite3.OperationalError:
        literal = _quote_fts_terms(query, keep_operators=False)
        if not literal:
            return []
        try:
            quoted = _quote_fts_terms(query, keep_operators=True)
            rows = conn.execute(sql, (quoted, limit)).fetchall()
        except sqlite3.OperationalError:
            rows = conn.execute(sql, (literal, limit)).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_all_citation_edges(conn: sqlite3.Connection) -> dict:
    """Return all papers and citation edges for graph export."""
    paper_rows = conn.execute(
        "SELECT DISTINCT p.id, p.title, p.year FROM papers p "
        "WHERE p.id IN (SELECT citing_paper_id FROM citations UNION SELECT cited_paper_id FROM citations)"
    ).fetchall()
    nodes = [{"id": r["id"], "title": r["title"], "year": r["year"]} for r in paper_rows]

    edge_rows = conn.execute(
        "SELECT citing_paper_id, cited_paper_id FROM citations"
    ).fetchall()
    edges = [{"from": r["citing_paper_id"], "to": r["cited_paper_id"]} for r in edge_rows]

    return {"nodes": nodes, "edges": edges}
