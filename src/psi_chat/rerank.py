"""Reorder search results with a cross-encoder, which reads the query and passage together.

Embeddings compare texts read separately, so they find the right topic but often not the
passage that answers the question. A cross-encoder is too slow for a whole library but fast
enough for the best few dozen passages.
"""

from __future__ import annotations

import logging

from sentence_transformers import CrossEncoder

log = logging.getLogger(__name__)

# None marks a model that failed to load, so that each search does not try it again.
_models: dict[str, CrossEncoder | None] = {}


def _get_model(name: str) -> CrossEncoder | None:
    if name not in _models:
        try:
            _models[name] = CrossEncoder(name, max_length=512)
        except (OSError, RuntimeError, ValueError) as e:
            log.warning("Search results will not be reranked: cannot load %s: %s", name, e)
            _models[name] = None
    return _models[name]


def rerank(query: str, hits: list[dict], model_name: str) -> list[dict]:
    """Return the hits, each with a text, by relevance to the query, updating their score.

    If the model cannot be loaded, returns them as they were.
    """
    model = _get_model(model_name) if hits else None
    if model is None:
        return hits
    scores = model.predict([(query, hit["text"]) for hit in hits], show_progress_bar=False)
    scored = [{**hit, "score": float(score)} for hit, score in zip(hits, scores)]
    return sorted(scored, key=lambda hit: hit["score"], reverse=True)
