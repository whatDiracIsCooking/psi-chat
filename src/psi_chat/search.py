"""Hybrid passage search: semantic and keyword rankings merged, then reranked.

Reference lists are left out.
"""

from __future__ import annotations

import logging
import sqlite3

from chromadb.errors import ChromaError

from .graph.chunks import get_page, index_chunks, papers_without_chunks, search_chunks
from .graph.queries import get_paper
from .ingest.chunk import is_reference_list
from .ingest.embed import get_chroma_client
from .ingest.embed import search as semantic_search
from .rerank import rerank

log = logging.getLogger(__name__)

# Passages taken from each ranking before merging. Some are dropped as references.
_POOL = 50
# Reciprocal rank fusion: a passage scores 1 / (_RRF_K + rank) in each ranking. 60 is the
# value from the original paper (Cormack et al., 2009).
_RRF_K = 60
# Merged passages given to the reranker.
_RERANK_POOL = 50


def hybrid_search(
    conn: sqlite3.Connection,
    query: str,
    chroma_path: str,
    model_name: str = "all-MiniLM-L6-v2",
    top_k: int = 5,
    paper_id: int | None = None,
    reranker_model: str = "",
) -> list[dict]:
    """Return the top-k passages for a query, best first.

    With a reranker_model, the best merged passages are reordered by that cross-encoder.

    Title, year and arXiv ID come from the papers table, since the copies in ChromaDB
    are not updated when a paper is linked after it was ingested. The score only ranks
    results within one search.
    """
    pool = max(_POOL, top_k * 4)
    where = {"paper_id": paper_id} if paper_id is not None else None
    semantic = [
        {
            "paper_id": r["metadata"]["paper_id"],
            "chunk_index": r["metadata"]["chunk_index"],
            "text": r["text"],
        }
        for r in semantic_search(query, chroma_path, model_name, top_k=pool, where=where)
        if not is_reference_list(r["text"])
    ]
    keyword = search_chunks(conn, query, limit=pool, paper_id=paper_id)

    merged: dict[tuple[int, int], dict] = {}
    for name, ranking in (("semantic", semantic), ("keyword", keyword)):
        for rank, hit in enumerate(ranking, 1):
            key = (hit["paper_id"], hit["chunk_index"])
            entry = merged.setdefault(key, {**hit, "score": 0.0, "matched_by": []})
            entry["score"] += 1 / (_RRF_K + rank)
            entry["matched_by"].append(name)

    ranked = sorted(merged.values(), key=lambda h: h["score"], reverse=True)
    if reranker_model:
        ranked = rerank(query, ranked[: max(_RERANK_POOL, top_k * 2)], reranker_model)

    results: list[dict] = []
    for hit in ranked:
        if len(results) == top_k:
            break
        paper = get_paper(conn, hit["paper_id"])
        if paper is None:
            continue  # removed from the library, but its embeddings were left behind
        results.append({
            **hit,
            "title": paper["title"],
            "arxiv_id": paper["arxiv_id"] or "",
            "year": paper["year"],
            "page": get_page(conn, hit["paper_id"], hit["chunk_index"]),
        })
    return results


def backfill_chunks(conn: sqlite3.Connection, chroma_path: str) -> int:
    """Index the passages of papers ingested before the passage index existed.

    Copies them from ChromaDB, so nothing is extracted or embedded again. Returns the
    number of papers indexed.
    """
    missing = papers_without_chunks(conn)
    if not missing:
        return 0
    try:
        collection = get_chroma_client(chroma_path).get_collection("papers")
    except ChromaError as e:
        log.warning("Cannot build the passage index: %s", e)
        return 0

    count = 0
    for paper_id in missing:
        stored = collection.get(where={"paper_id": paper_id}, include=["documents", "metadatas"])
        chunks = {
            meta["chunk_index"]: text
            for meta, text in zip(stored["metadatas"], stored["documents"])
        }
        if chunks:
            index_chunks(conn, paper_id, chunks)
            count += 1
    return count
