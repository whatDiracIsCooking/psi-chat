"""Ingest orchestrator: extract text, chunk, embed, and update the database."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from ..graph.chunks import index_chunks
from .chunk import chunk_text
from .embed import embed_and_store
from .extract import extract_pages, join_pages
from .pages import locate_chunks

log = logging.getLogger(__name__)


def ingest_paper(
    paper_id: int,
    pdf_path: Path,
    text_dir: Path,
    chroma_path: str,
    metadata: dict,
    model_name: str = "all-MiniLM-L6-v2",
    db_conn=None,
) -> dict:
    """Run the full extract -> chunk -> embed pipeline for a single paper.

    If {text_dir}/{paper_id}.txt already exists, uses it instead of extracting.
    When db_conn is provided, also populates the FTS5 indexes and the passages' page numbers.
    """
    text_dir.mkdir(parents=True, exist_ok=True)
    text_path = text_dir / f"{paper_id}.txt"

    pages = None
    if text_path.exists():
        text = text_path.read_text(encoding="utf-8")
        log.info("Using existing text for paper %d: %s", paper_id, text_path)
    else:
        pages = extract_pages(pdf_path)
        text = join_pages(pages, pdf_path.name)
        text_path.write_text(text, encoding="utf-8")

    chunks = chunk_text(text)
    num_chunks = embed_and_store(paper_id, chunks, metadata, chroma_path, model_name)

    if db_conn is not None and text.strip():
        db_conn.execute("DELETE FROM papers_fts WHERE rowid = ?", (paper_id,))
        db_conn.execute(
            "INSERT INTO papers_fts(rowid, text) VALUES (?, ?)",
            (paper_id, text),
        )
        db_conn.commit()
        located = find_pages(chunks, pdf_path, pages)
        index_chunks(db_conn, paper_id, dict(enumerate(chunks)), dict(enumerate(located)))

    log.info("Ingested paper %d: %d chunks", paper_id, num_chunks)
    return {"text_path": str(text_path), "num_chunks": num_chunks}


def find_pages(
    chunks: list[str], pdf_path: Path, pages: list[str] | None = None
) -> list[int | None]:
    """Return the PDF page of each chunk, reading the PDF unless its pages are given.

    Page numbers are an extra, so a PDF that cannot be read gives None for every chunk.
    """
    if pages is None:
        try:
            pages = extract_pages(pdf_path)
        except (OSError, RuntimeError, ValueError) as e:
            log.warning("No page numbers for %s: %s", pdf_path.name, e)
            pages = []
    return locate_chunks(chunks, pages)


def ingest_all_pending(
    db_conn,
    data_dir: Path,
    chroma_path: str,
    model_name: str = "all-MiniLM-L6-v2",
) -> int:
    """Ingest all papers that have a PDF but haven't been ingested yet."""
    rows = db_conn.execute(
        "SELECT id, title, arxiv_id, doi, year, pdf_path FROM papers "
        "WHERE ingested = 0 AND pdf_path IS NOT NULL"
    ).fetchall()

    count = 0
    for row in rows:
        pdf_path = Path(row["pdf_path"])
        if not pdf_path.is_absolute():
            pdf_path = data_dir / pdf_path

        if not pdf_path.exists():
            log.warning("PDF not found for paper %d: %s", row["id"], pdf_path)
            continue

        metadata = {
            "title": row["title"],
            "arxiv_id": row["arxiv_id"] or "",
            "doi": row["doi"] or "",
            "year": row["year"],
        }

        result = ingest_paper(
            row["id"], pdf_path, data_dir / "texts", chroma_path, metadata, model_name,
            db_conn=db_conn,
        )

        db_conn.execute(
            "UPDATE papers SET text_path = ?, ingested = 1 WHERE id = ?",
            (result["text_path"], row["id"]),
        )
        db_conn.commit()
        count += 1
        log.info("Ingested %d/%d: %s", count, len(rows), row["title"])

    return count
