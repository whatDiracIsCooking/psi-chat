"""Measure search quality against questions whose relevant papers are known."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

from .graph.queries import find_by_identifier, find_paper
from .ingest.chunk import is_reference_list

DEPTH = 10  # passages retrieved per question
TOP = 5  # passages a reader sees by default


def load_questions(path: Path) -> list[dict]:
    """Read a JSON list of {"question": str, "papers": ["doi:...", "arxiv:...", "title:..."]}.

    A question about one passage also has "pages": the PDF pages in its one paper that answer it.
    """
    questions = json.loads(path.read_text(encoding="utf-8"))
    for q in questions if isinstance(questions, list) else [questions]:
        if q is questions or not isinstance(q, dict) or not (q.get("question") and q.get("papers")):
            raise ValueError(f"expected a list of questions, each with papers; got {q!r}")
        if q.get("pages") and len(q["papers"]) != 1:
            raise ValueError(f"a question with pages must name exactly one paper; got {q!r}")
    return questions


def resolve_paper(conn: sqlite3.Connection, ref: str) -> int | None:
    """Return the ID of the paper a benchmark reference names, if it is in the library."""
    kind, _, value = ref.partition(":")
    if kind == "doi":
        paper = find_by_identifier(conn, doi=value)
    elif kind == "arxiv":
        paper = find_by_identifier(conn, arxiv_id=value)
    elif kind == "title":
        paper = next(iter(find_paper(conn, title_search=value)), None)
    else:
        raise ValueError(f"unknown reference {ref!r}: use doi:, arxiv: or title:")
    return paper["id"] if paper else None


def score_question(
    results: list[dict], relevant: set[int], pages: list[int] | None = None
) -> dict:
    """Score one ranked list of passages, each with a paper_id, page and text.

    With pages, only passages on those pages count.
    """
    good = [r["paper_id"] in relevant and (not pages or r["page"] in pages) for r in results]
    ranks = [i for i, is_good in enumerate(good, 1) if is_good]
    found = {r["paper_id"] for r, is_good in zip(results, good) if is_good}
    return {
        "first_rank": ranks[0] if ranks else None,
        "first": bool(ranks) and ranks[0] == 1,
        "hit": bool(ranks) and ranks[0] <= TOP,
        "precision": sum(good[:TOP]) / TOP,
        "reciprocal_rank": 1 / ranks[0] if ranks else 0.0,
        "coverage": len(found) / min(DEPTH, len(relevant)),
        "references": sum(is_reference_list(r["text"]) for r in results[:TOP]),
    }


def run(
    conn: sqlite3.Connection,
    questions: list[dict],
    searchers: dict[str, Callable[[str], list[dict]]],
) -> tuple[list[dict], list[str]]:
    """Score every question with every searcher.

    Returns one row per question, with its scores by searcher name, and the references
    to papers that are not in this library. Questions left with no paper are skipped.
    """
    rows, missing = [], []
    for q in questions:
        ids = {ref: resolve_paper(conn, ref) for ref in q["papers"]}
        missing += [ref for ref, paper_id in ids.items() if paper_id is None]
        relevant = {paper_id for paper_id in ids.values() if paper_id is not None}
        if relevant:
            scores = {
                name: score_question(search(q["question"]), relevant, q.get("pages"))
                for name, search in searchers.items()
            }
            rows.append({
                "question": q["question"], "exact": bool(q.get("pages")), "scores": scores
            })
    return rows, missing


def summarize(rows: list[dict], name: str) -> dict:
    """Average one searcher's scores over all questions."""
    scores = [row["scores"][name] for row in rows]
    n = len(scores)
    return {
        "first": sum(s["first"] for s in scores) / n,
        "hit": sum(s["hit"] for s in scores) / n,
        "precision": sum(s["precision"] for s in scores) / n,
        "mrr": sum(s["reciprocal_rank"] for s in scores) / n,
        "coverage": sum(s["coverage"] for s in scores) / n,
        "references": sum(s["references"] for s in scores) / (TOP * n),
    }
