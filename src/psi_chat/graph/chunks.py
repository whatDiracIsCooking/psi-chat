"""Passage-level full-text index, used by hybrid search."""

from __future__ import annotations

import re
import sqlite3

from ..ingest.chunk import is_reference_list

# PDFs often store "fi" as one character, which FTS5 does not match with "fi".
_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"})
_TERM = re.compile(r"\w+(?:[-‐‑–−]\w+)*")
_STOPWORDS = frozenset(re.findall(
    r"\w+",
    "a an and any are as at be been by can could did do does for from had has have how i if in "
    "into is it its me my not of on or our should so than that the their them then there these "
    "they this those to was we were what when where which who why will with would you",
))


def index_chunks(
    conn: sqlite3.Connection,
    paper_id: int,
    chunks: dict[int, str],
    pages: dict[int, int | None] | None = None,
) -> None:
    """Replace a paper's passages, given as {chunk_index: text}, with their PDF pages if known."""
    pages = pages or {}
    with conn:
        delete_chunks(conn, paper_id)
        conn.executemany(
            "INSERT INTO chunks (paper_id, chunk_index, is_reference, page, text) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (paper_id, i, is_reference_list(text), pages.get(i), text.translate(_LIGATURES))
                for i, text in sorted(chunks.items())
            ],
        )


def delete_chunks(conn: sqlite3.Connection, paper_id: int) -> None:
    """Delete a paper's passages. The caller commits."""
    conn.execute("DELETE FROM chunks WHERE paper_id = ?", (paper_id,))


def papers_without_chunks(conn: sqlite3.Connection) -> list[int]:
    """Return the IDs of ingested papers that have no passages in the index."""
    rows = conn.execute(
        "SELECT id FROM papers WHERE ingested = 1 "
        "AND id NOT IN (SELECT paper_id FROM chunks) ORDER BY id"
    ).fetchall()
    return [r["id"] for r in rows]


def get_chunks(conn: sqlite3.Connection, paper_id: int) -> dict[int, str]:
    """Return a paper's passages in document order, as {chunk_index: text}."""
    rows = conn.execute(
        "SELECT chunk_index, text FROM chunks WHERE paper_id = ? ORDER BY chunk_index", (paper_id,)
    )
    return {r["chunk_index"]: r["text"] for r in rows}


def get_page(conn: sqlite3.Connection, paper_id: int, chunk_index: int) -> int | None:
    """Return the PDF page a passage is on, counted from 1, or None if unknown."""
    row = conn.execute(
        "SELECT page FROM chunks WHERE paper_id = ? AND chunk_index = ?", (paper_id, chunk_index)
    ).fetchone()
    return row["page"] if row else None


def set_pages(conn: sqlite3.Connection, paper_id: int, pages: dict[int, int | None]) -> None:
    """Store the PDF page of each of a paper's passages, given as {chunk_index: page}."""
    with conn:
        conn.executemany(
            "UPDATE chunks SET page = ? WHERE paper_id = ? AND chunk_index = ?",
            [(page, paper_id, i) for i, page in pages.items()],
        )


def papers_without_pages(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return the id, title and pdf_path of papers none of whose passages has a page."""
    return conn.execute(
        "SELECT id, title, pdf_path FROM papers WHERE pdf_path IS NOT NULL "
        "AND id IN (SELECT paper_id FROM chunks GROUP BY paper_id HAVING COUNT(page) = 0) "
        "ORDER BY id"
    ).fetchall()


def _match_any(query: str) -> str:
    """Turn a question into an FTS5 query matching passages with any of its words.

    BM25 ranks passages with more of the words, and rarer ones, first. Hyphenated terms
    become phrases, which also match other dashes and a space.
    """
    terms = _TERM.findall(query.translate(_LIGATURES))
    content = [t for t in terms if t.lower() not in _STOPWORDS]
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(content or terms))


def search_chunks(
    conn: sqlite3.Connection, query: str, limit: int = 50, paper_id: int | None = None
) -> list[dict]:
    """Rank passages by BM25 keyword match, leaving out reference lists."""
    match = _match_any(query)
    if not match:
        return []
    sql = (
        "SELECT c.paper_id, c.chunk_index, c.text FROM chunks_fts f "
        "JOIN chunks c ON c.id = f.rowid WHERE chunks_fts MATCH ? AND c.is_reference = 0"
    )
    params: list = [match]
    if paper_id is not None:
        sql += " AND c.paper_id = ?"
        params.append(paper_id)
    rows = conn.execute(sql + " ORDER BY f.rank LIMIT ?", [*params, limit]).fetchall()
    return [dict(r) for r in rows]
