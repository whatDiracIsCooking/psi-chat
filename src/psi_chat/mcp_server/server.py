"""FastMCP server factory exposing 11 paper-library tools for Claude."""

from __future__ import annotations

import hmac
from pathlib import Path

from fastmcp import FastMCP
from fastmcp.server.auth import AccessToken, TokenVerifier

from ..config import CHROMA_PATH, DATA_DIR, EMBEDDING_MODEL, MCP_TOKEN, SQLITE_PATH, TEXT_DIR
from ..graph.db import init_db
from ..graph.queries import (
    get_citations,
    get_citation_graph,
    get_common_references,
    get_most_cited,
    get_paper,
    get_references,
    get_tags,
    list_papers as _list_papers,
    search_fulltext as _search_fulltext,
)
from ..ingest.embed import find_related as _find_related, search as _search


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

    @app.tool()
    def search_papers(query: str, top_k: int = 5) -> list[dict]:
        """Search across all ingested papers for passages relevant to a query.

        Returns passages with paper attribution (title, paper_id, year).
        """
        top_k = max(1, min(top_k, 50))
        results = _search(query, CHROMA_PATH, EMBEDDING_MODEL, top_k=top_k)
        return [
            {
                "text": r["text"],
                "score": r.get("score"),
                "title": r["metadata"].get("title", ""),
                "paper_id": r["metadata"].get("paper_id"),
                "arxiv_id": r["metadata"].get("arxiv_id", ""),
                "year": r["metadata"].get("year"),
            }
            for r in results
        ]

    @app.tool()
    def search_paper(query: str, paper_id: int, top_k: int = 5) -> list[dict]:
        """Search within a specific paper for relevant passages."""
        top_k = max(1, min(top_k, 50))
        results = _search(
            query, CHROMA_PATH, EMBEDDING_MODEL, top_k=top_k, where={"paper_id": paper_id}
        )
        return [
            {"text": r["text"], "score": r.get("score"), "chunk_index": r["metadata"].get("chunk_index")}
            for r in results
        ]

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
    def get_paper_citations(paper_id: int) -> list[dict]:
        """Get papers that cite this paper (incoming citations)."""
        rows = get_citations(db, paper_id)
        return [
            {"id": p["id"], "title": p["title"], "year": p.get("year"), "arxiv_id": p.get("arxiv_id", "")}
            for p in rows
        ]

    @app.tool()
    def get_paper_references(paper_id: int) -> list[dict]:
        """Get papers that this paper references (outgoing citations)."""
        rows = get_references(db, paper_id)
        return [
            {"id": p["id"], "title": p["title"], "year": p.get("year"), "arxiv_id": p.get("arxiv_id", "")}
            for p in rows
        ]

    @app.tool()
    def get_citation_network(paper_id: int, depth: int = 1) -> dict:
        """Get the citation graph around a paper.

        Returns center paper, all connected nodes, and directed edges.
        """
        depth = max(1, min(depth, 3))
        graph = get_citation_graph(db, paper_id, depth=depth)
        return {
            "center": {"id": graph["center"]["id"], "title": graph["center"]["title"]} if graph["center"] else None,
            "nodes": [{"id": n["id"], "title": n["title"], "year": n.get("year")} for n in graph["nodes"]],
            "edges": graph["edges"],
        }

    @app.tool()
    def find_common_references(paper_id_a: int, paper_id_b: int) -> list[dict]:
        """Find papers cited by both paper A and paper B.

        Useful for discovering shared intellectual foundations.
        """
        rows = get_common_references(db, paper_id_a, paper_id_b)
        return [
            {"id": p["id"], "title": p["title"], "year": p.get("year"), "arxiv_id": p.get("arxiv_id", "")}
            for p in rows
        ]

    @app.tool()
    def keyword_search(query: str, limit: int = 20) -> list[dict]:
        """Full-text keyword search over ingested paper text (FTS5).

        Returns matching papers with text snippets. Use search_papers for semantic similarity.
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
