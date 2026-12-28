"""FastMCP server factory exposing 7 paper-library tools for Claude."""

from __future__ import annotations

import hmac
from pathlib import Path

from fastmcp import FastMCP
from fastmcp.server.auth import AccessToken, TokenVerifier

from ..config import (
    CHROMA_PATH,
    DATA_DIR,
    EMBEDDING_MODEL,
    MCP_TOKEN,
    RERANKER_MODEL,
    SQLITE_PATH,
)
from ..graph.db import init_db
from ..graph.queries import (
    get_paper,
    get_tags,
    list_papers as _list_papers,
    search_fulltext as _search_fulltext,
)
from ..ingest.embed import find_related as _find_related
from ..search import backfill_chunks, hybrid_search


class BearerTokenVerifier(TokenVerifier):
    """Accept only requests carrying the configured bearer token."""

    def __init__(self, token: str):
        super().__init__()
        self._token = token.encode()

    async def verify_token(self, token: str) -> AccessToken | None:
        if not hmac.compare_digest(token.encode(), self._token):
            return None
        return AccessToken(token=token, client_id="psi-client", scopes=[])


def create_app() -> FastMCP:
    """Create and return a configured FastMCP app with all tools registered.

    If PSI_MCP_TOKEN is set, HTTP requests must send it as a bearer token.
    The stdio transport is local and does not use it.
    """
    auth = BearerTokenVerifier(MCP_TOKEN) if MCP_TOKEN else None
    app = FastMCP("psi-chat", auth=auth)
    db = init_db(SQLITE_PATH)
    backfill_chunks(db, CHROMA_PATH)

    @app.tool()
    def search_papers(query: str, top_k: int = 5) -> list[dict]:
        """Search across all ingested papers for passages relevant to a query.

        Combines semantic similarity with keyword matching, so both paraphrases and exact
        terms work. Reference lists are left out. Returns passages with paper attribution
        (title, paper_id, year), best first; matched_by says which search found each one.
        page counts the PDF's pages from 1, so it can differ from the printed number. It is
        null if unknown.
        """
        top_k = max(1, min(top_k, 50))
        return hybrid_search(
            db, query, CHROMA_PATH, EMBEDDING_MODEL, top_k=top_k, reranker_model=RERANKER_MODEL
        )

    @app.tool()
    def search_paper(query: str, paper_id: int, top_k: int = 5) -> list[dict]:
        """Search within a specific paper for relevant passages, by meaning and keywords.

        Leaves out the paper's reference list. page counts the PDF's pages from 1 (null if
        unknown).
        """
        top_k = max(1, min(top_k, 50))
        results = hybrid_search(
            db,
            query,
            CHROMA_PATH,
            EMBEDDING_MODEL,
            top_k=top_k,
            paper_id=paper_id,
            reranker_model=RERANKER_MODEL,
        )
        keys = ("text", "page", "score", "chunk_index", "matched_by")
        return [{k: r[k] for k in keys} for r in results]

    @app.tool()
    def list_papers(year: int | None = None, tag: str | None = None, limit: int = 50) -> list[dict]:
        """List papers in the library, optionally filtered by year and/or tag."""
        limit = max(1, min(limit, 500))
        rows = _list_papers(db, year=year, tag=tag, limit=limit)
        return [
            {
                "id": p["id"],
                "title": p["title"],
                "authors": p.get("authors", []),
                "year": p.get("year"),
                "arxiv_id": p.get("arxiv_id", ""),
                "doi": p.get("doi", ""),
                "ingested": bool(p.get("ingested")),
            }
            for p in rows
        ]

    @app.tool()
    def get_paper_details(paper_id: int) -> dict:
        """Get full metadata for a specific paper including abstract."""
        p = get_paper(db, paper_id)
        if not p:
            return {"error": f"Paper #{paper_id} not found"}
        return {
            "id": p["id"],
            "title": p["title"],
            "authors": p.get("authors", []),
            "year": p.get("year"),
            "arxiv_id": p.get("arxiv_id", ""),
            "doi": p.get("doi", ""),
            "s2_id": p.get("s2_id", ""),
            "abstract": p.get("abstract", ""),
            "ingested": bool(p.get("ingested")),
            "tags": get_tags(db, paper_id),
        }

    @app.tool()
    def get_paper_text(paper_id: int) -> str:
        """Get the full extracted text of a paper.

        Use search_paper for targeted passage retrieval instead of reading full text.
        """
        p = get_paper(db, paper_id)
        if not p or not p.get("text_path"):
            return f"No text available for paper #{paper_id}"

        text_path = Path(p["text_path"])
        if not text_path.is_absolute():
            text_path = DATA_DIR / text_path

        if not text_path.exists():
            return f"Text file not found for paper #{paper_id}"

        return text_path.read_text(encoding="utf-8")

    @app.tool()
    def keyword_search(query: str, limit: int = 20) -> list[dict]:
        """Full-text keyword search over ingested paper text (FTS5).

        Returns matching papers with text snippets, reference lists included. Use
        search_papers for passages that answer a question.
        """
        limit = max(1, min(limit, 100))
        results = _search_fulltext(db, query, limit=limit)
        return [
            {
                "id": r["id"],
                "title": r.get("title", ""),
                "year": r.get("year"),
                "snippet": r.get("snippet", ""),
            }
            for r in results
        ]

    @app.tool()
    def get_related_papers(paper_id: int, top_k: int = 5) -> list[dict]:
        """Find papers most similar to the given paper via embedding similarity.

        Useful for finding related work. Requires the paper to be ingested.
        """
        top_k = max(1, min(top_k, 20))
        results = _find_related(paper_id, CHROMA_PATH, EMBEDDING_MODEL, top_k=top_k)
        return results

    return app
