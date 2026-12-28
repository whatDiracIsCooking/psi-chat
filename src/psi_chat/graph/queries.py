"""Queries for paper lookup, listing, tags, and FTS5 search."""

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


def find_by_identifier(
    conn: sqlite3.Connection, *, arxiv_id: str = "", doi: str = ""
) -> dict | None:
    """Find a paper by arXiv ID or DOI. DOIs are compared ignoring case."""
    row = None
    if arxiv_id:
        row = conn.execute("SELECT * FROM papers WHERE arxiv_id = ?", (arxiv_id,)).fetchone()
    if row is None and doi:
        row = conn.execute("SELECT * FROM papers WHERE LOWER(doi) = LOWER(?)", (doi,)).fetchone()
    return _row_to_dict(row)


def apply_match(conn: sqlite3.Connection, paper_id: int, match: dict) -> int | None:
    """Store looked-up metadata on a paper, keeping what the match leaves blank.

    If another paper already has the match's S2 ID, arXiv ID or DOI, changes nothing and
    returns that paper's ID.
    """
    other = conn.execute(
        "SELECT id FROM papers WHERE id != ? AND (s2_id = NULLIF(?, '') "
        "OR arxiv_id = NULLIF(?, '') OR LOWER(doi) = LOWER(NULLIF(?, '')))",
        (paper_id, match.get("s2_id"), match.get("arxiv_id"), match.get("doi")),
    ).fetchone()
    if other:
        return other["id"]
    conn.execute(
        "UPDATE papers SET s2_id=COALESCE(NULLIF(?, ''), s2_id), "
        "arxiv_id=COALESCE(NULLIF(?, ''), arxiv_id), "
        "doi=COALESCE(NULLIF(?, ''), doi), "
        "authors=COALESCE(NULLIF(?, '[]'), authors), "
        "abstract=COALESCE(NULLIF(?, ''), abstract), "
        "year=COALESCE(?, year) "
        "WHERE id=?",
        (
            match.get("s2_id"),
            match.get("arxiv_id", ""),
            match.get("doi", ""),
            json.dumps(match.get("authors", [])),
            match.get("abstract", ""),
            match.get("year"),
            paper_id,
        ),
    )
    conn.commit()
    return None


_CITATION_STUBS = (
    "FROM papers WHERE source = 'stub' AND COALESCE(ingested, 0) = 0 "
    "AND pdf_path IS NULL AND text_path IS NULL "
    "AND id NOT IN (SELECT paper_id FROM tags)"
)


def list_citation_stubs(conn: sqlite3.Connection) -> list[dict]:
    """Return placeholder papers that only the removed citation graph created."""
    rows = conn.execute(f"SELECT id, title {_CITATION_STUBS} ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def delete_citation_leftovers(conn: sqlite3.Connection) -> int:
    """Drop the old citations table and its placeholder papers in one transaction."""
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DROP TABLE IF EXISTS citations")
        removed = conn.execute(f"DELETE {_CITATION_STUBS}").rowcount
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return removed
