"""Sentence-transformer embedding and ChromaDB vector storage/search."""

from __future__ import annotations

import re

from sentence_transformers import SentenceTransformer
import chromadb

_DISPLAY_MATH = re.compile(r"\$\$.*?\$\$", re.DOTALL)
_INLINE_MATH = re.compile(r"\$([^$\n]+)\$")
# Real LaTeX or a table, as opposed to a stray dollar sign.
_HAS_MARKUP = re.compile(r"\$\$|\$[^$\n]*[\\_^][^$\n]*\$|<table")
_LATEX_LAYOUT = re.compile(
    r"\\(?:math(?:bf|rm|cal|scr)|boldsymbol|text|bar|overline|hat|tilde|left|right|big|Big|quad"
    r"|begin|end)\b"
)
_MIN_PROSE_LETTERS = 40

_model: SentenceTransformer | None = None
_model_name = ""


def get_model(model_name: str = "all-MiniLM-L6-v2") -> SentenceTransformer:
    """Return a cached SentenceTransformer instance, loading on first call."""
    global _model, _model_name
    if _model is None or _model_name != model_name:
        _model = SentenceTransformer(model_name)
        _model_name = model_name
    return _model


def get_chroma_client(path: str) -> chromadb.ClientAPI:
    """Return a ChromaDB PersistentClient for the given directory."""
    return chromadb.PersistentClient(path=path)


def _plain_math(latex: str) -> str:
    r"""Reduce LaTeX to its symbol names: \mathbf{x}_{i} becomes "x i"."""
    text = re.sub(r"[\\{}_^$&]", " ", _LATEX_LAYOUT.sub(" ", latex))
    return re.sub(r"\s+", " ", text).strip()


def embedding_text(chunk: str) -> str:
    """Return the text to embed for a chunk: its prose, without LaTeX or table markup.

    The default model reads only 256 tokens and knows no LaTeX, so equations crowd out
    the words a search has to match. The chunk itself is stored and returned unchanged.
    """
    if not _HAS_MARKUP.search(chunk):
        return chunk
    prose = _INLINE_MATH.sub(lambda m: _plain_math(m[1]), _DISPLAY_MATH.sub(" ", chunk))
    prose = re.sub(r"\s+", " ", re.sub(r"<[^<>]+>", " ", prose)).strip()
    if sum(c.isalpha() for c in prose) < _MIN_PROSE_LETTERS:
        return _plain_math(chunk)  # nothing but equations
    return prose


def embed_and_store(
    paper_id: int,
    chunks: list[str],
    metadata: dict,
    chroma_path: str,
    model_name: str = "all-MiniLM-L6-v2",
) -> int:
    """Embed text chunks and upsert them into the ChromaDB 'papers' collection."""
    if not chunks:
        return 0

    model = get_model(model_name)
    client = get_chroma_client(chroma_path)
    collection = client.get_or_create_collection("papers")

    embeddings = model.encode([embedding_text(c) for c in chunks]).tolist()

    ids = [f"{paper_id}_{i}" for i in range(len(chunks))]
    metadatas = [
        {
            "paper_id": paper_id,
            "title": metadata.get("title", ""),
            "arxiv_id": metadata.get("arxiv_id", ""),
            "doi": metadata.get("doi", ""),
            "year": metadata.get("year") or 0,
            "chunk_index": i,
        }
        for i in range(len(chunks))
    ]

    collection.upsert(ids=ids, documents=chunks, embeddings=embeddings, metadatas=metadatas)
    return len(chunks)


def find_related(
    paper_id: int,
    chroma_path: str,
    model_name: str = "all-MiniLM-L6-v2",
    top_k: int = 5,
) -> list[dict]:
    """Find papers most similar to the given paper via embedding cosine similarity."""
    client = get_chroma_client(chroma_path)

    try:
        collection = client.get_collection("papers")
    except Exception:
        return []

    paper_chunks = collection.get(
        where={"paper_id": paper_id},
        limit=1,
        include=["embeddings"],
    )
    if not paper_chunks["ids"]:
        return []

    results = collection.query(
        query_embeddings=[paper_chunks["embeddings"][0]],
        n_results=top_k * 5,
    )

    seen: dict[int, dict] = {}
    for i in range(len(results["ids"][0])):
        meta = results["metadatas"][0][i] if results["metadatas"] else {}
        pid = meta.get("paper_id")
        if pid is None or pid == paper_id:
            continue
        if pid not in seen:
            score = 1 - results["distances"][0][i] if results["distances"] else 0
            seen[pid] = {
                "paper_id": pid,
                "title": meta.get("title", ""),
                "score": score,
            }

    ranked = sorted(seen.values(), key=lambda x: x["score"], reverse=True)
    return ranked[:top_k]


def search(
    query: str,
    chroma_path: str,
    model_name: str = "all-MiniLM-L6-v2",
    top_k: int = 5,
    where: dict | None = None,
) -> list[dict]:
    """Query ChromaDB for the top-k chunks most similar to the query string."""
    model = get_model(model_name)
    client = get_chroma_client(chroma_path)

    try:
        collection = client.get_collection("papers")
    except Exception:
        return []

    embedding = model.encode([query]).tolist()
    kwargs: dict = {
        "query_embeddings": embedding,
        "n_results": top_k,
    }
    if where:
        kwargs["where"] = where

    results = collection.query(**kwargs)

    output = []
    for i in range(len(results["ids"][0])):
        output.append({
            "id": results["ids"][0][i],
            "text": results["documents"][0][i],
            "score": 1 - results["distances"][0][i] if results["distances"] else None,
            "metadata": results["metadatas"][0][i] if results["metadatas"] else {},
        })
    return output
