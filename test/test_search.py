"""Tests for hybrid search, the passage index and the search benchmark."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from psi_chat import benchmark, rerank, search
from psi_chat.graph.chunks import (
    index_chunks,
    papers_without_chunks,
    papers_without_pages,
    search_chunks,
    set_pages,
)
from psi_chat.ingest import embed
from psi_chat.ingest.chunk import is_reference_list

REFERENCES = (
    "(22) Finley, J.; Malmqvist, P. Å.; Roos, B. O. The Multi-State CASPT2 Method. Chem. Phys. "
    "Lett. 1998, 288, 299-306. (23) Granovsky, A. A. Intruder states. J. Chem. Phys. 2011, 134, 214113."
)


@pytest.fixture
def library(db):
    """Two papers: one on intruder states, with a reference list, and one on integrals."""
    db.executemany(
        "INSERT INTO papers (id, title, year, doi, ingested) VALUES (?, ?, ?, ?, 1)",
        [(1, "Intruders", 2024, "10.1/A"), (2, "Integrals", 2025, "10.1/B")],
    )
    index_chunks(db, 1, {0: "An intruder state makes the denominator vanish.", 1: REFERENCES})
    index_chunks(db, 2, {0: "The Boys function by density ﬁtting with multi–GPU codes."})
    return db


def _semantic_hit(paper_id, chunk_index, text):
    meta = {"paper_id": paper_id, "chunk_index": chunk_index, "title": "stale", "year": 0}
    return {"text": text, "score": 0.5, "metadata": meta}


@pytest.mark.parametrize(
    "text",
    [
        REFERENCES,
        "[12] C. Eckart and G. Young, One matrix, Psychometrika, 1936. [13] A. Edelman, 1989.",
        "theory,” (2001). 40C. Angeli and J. Malrieu, “n-electron” (2002). 41K. Dyall, “The” (1995).",
        "pp. 211–217, 2024. 9. Tsuji, S.; Ito, Y. Bulk evaluation 2024. 10. Fujii, H. Shells 2025.",
    ],
)
def test_reference_lists_are_recognised(text):
    assert is_reference_list(text)


@pytest.mark.parametrize(
    "text",
    [
        (
            "In 1998, Finley et al. introduced MS-CASPT2, which Granovsky extended in 2011 [22, 23]. "
            "Both suffer from intruder states when a denominator is close to zero."
        ),
        (
            "The line is a linear fit to the data.\nJournal of Chemical Theory and Computation\n"
            "Article\nDOI: 10.1021/acs.jctc.9b01095\nJ. Chem. Theory Comput. 2020, 16, 1-12"
        ),
    ],
)
def test_prose_and_page_footers_are_not_references(text):
    assert not is_reference_list(text)


def test_search_chunks_matches_any_word_and_skips_references(library):
    hits = search_chunks(library, "What are intruder states?")
    assert [(h["paper_id"], h["chunk_index"]) for h in hits] == [(1, 0)]


@pytest.mark.parametrize("query", ["density fitting", "multi-GPU", 'Boys "function (AND', "boys*"])
def test_search_chunks_handles_ligatures_dashes_and_syntax(library, query):
    assert [h["paper_id"] for h in search_chunks(library, query)] == [2]


def test_search_chunks_without_words(library):
    assert search_chunks(library, "?!") == []


def test_reindexing_and_removing_a_paper_update_the_index(library):
    index_chunks(library, 1, {0: "Level shifts."})
    assert search_chunks(library, "intruder") == []
    assert len(search_chunks(library, "level shift")) == 1
    library.execute("DELETE FROM papers WHERE id = 1")
    assert search_chunks(library, "level shift") == []


def test_hybrid_merges_rankings_and_uses_current_metadata(library):
    semantic = [
        _semantic_hit(1, 1, REFERENCES),
        _semantic_hit(9, 0, "Embeddings of a paper that was removed."),
        _semantic_hit(2, 0, "The Boys function"),
        _semantic_hit(1, 0, "An intruder state"),
    ]
    with patch.object(search, "semantic_search", return_value=semantic):
        results = search.hybrid_search(library, "intruder state", "unused")

    assert [(r["paper_id"], r["chunk_index"]) for r in results] == [(1, 0), (2, 0)]
    assert results[0]["matched_by"] == ["semantic", "keyword"]
    assert (results[1]["title"], results[1]["year"]) == ("Integrals", 2025)


def test_hybrid_restricted_to_one_paper(library):
    with patch.object(search, "semantic_search", return_value=[]) as semantic:
        results = search.hybrid_search(library, "state function", "unused", paper_id=2)
    assert [r["paper_id"] for r in results] == [2]
    assert semantic.call_args.kwargs["where"] == {"paper_id": 2}


class FakeCrossEncoder:
    """Scores a passage by how often it says "best"."""

    def __init__(self, name, **kwargs):
        if name == "missing":
            raise OSError("not cached")

    def predict(self, pairs, **kwargs):
        return [text.count("best") for _, text in pairs]


@pytest.fixture
def fake_reranker(monkeypatch):
    monkeypatch.setattr(rerank, "CrossEncoder", FakeCrossEncoder)
    monkeypatch.setattr(rerank, "_models", {})


@pytest.mark.parametrize(("model", "expected"), [("fake", [2, 1]), ("missing", [1, 2]), ("", [1, 2])])
def test_reranker_reorders_and_is_optional(library, fake_reranker, model, expected):
    semantic = [_semantic_hit(1, 0, "good"), _semantic_hit(2, 0, "best")]
    with (
        patch.object(search, "semantic_search", return_value=semantic),
        patch.object(search, "search_chunks", return_value=[]),
    ):
        results = search.hybrid_search(library, "q", "unused", reranker_model=model)
    assert [r["paper_id"] for r in results] == expected


def test_results_have_pages(library):
    library.execute("UPDATE papers SET pdf_path = 'x.pdf'")
    assert [r["id"] for r in papers_without_pages(library)] == [1, 2]
    set_pages(library, 1, {0: 7, 1: None})
    assert [r["id"] for r in papers_without_pages(library)] == [2]
    with patch.object(search, "semantic_search", return_value=[]):
        results = search.hybrid_search(library, "intruder Boys", "unused")
    assert {r["paper_id"]: r["page"] for r in results} == {1: 7, 2: None}


def test_backfill_copies_passages_from_chroma(library, tmp_path):
    library.execute("INSERT INTO papers (id, title, ingested) VALUES (3, 'Old', 1)")
    collection = embed.get_chroma_client(str(tmp_path)).get_or_create_collection("papers")
    collection.add(
        ids=["3_0", "3_1"],
        documents=["Zero-field splitting.", "Second passage."],
        embeddings=[[0.0, 1.0], [1.0, 0.0]],
        metadatas=[{"paper_id": 3, "chunk_index": i} for i in range(2)],
    )
    assert papers_without_chunks(library) == [3]
    assert search.backfill_chunks(library, str(tmp_path)) == 1
    assert search_chunks(library, "zero-field")[0]["paper_id"] == 3
    assert search.backfill_chunks(library, str(tmp_path)) == 0


def test_model_is_loaded_once_per_name(monkeypatch):
    monkeypatch.setattr(embed, "_model", None)
    monkeypatch.setattr(embed, "_model_name", "")
    with patch.object(embed, "SentenceTransformer", side_effect=lambda name: object()) as load:
        assert embed.get_model("a") is embed.get_model("a")
        embed.get_model("b")
    assert load.call_count == 2


def test_benchmark_scores(library):
    questions = [
        {"question": "intruders?", "papers": ["doi:10.1/a", "title:Integrals"]},
        {"question": "absent?", "papers": ["arxiv:2401.00001"]},
    ]
    results = [{"paper_id": 7, "text": REFERENCES}, {"paper_id": 1, "text": "prose"}]
    rows, missing = benchmark.run(library, questions, {"s": lambda q: results})

    assert missing == ["arxiv:2401.00001"]
    assert len(rows) == 1
    assert rows[0]["scores"]["s"]["first_rank"] == 2
    assert benchmark.summarize(rows, "s") == {
        "first": 0.0, "hit": 1.0, "precision": 0.2, "mrr": 0.5, "coverage": 0.5, "references": 0.2,
    }


def test_benchmark_with_pages_needs_the_right_page():
    results = [{"paper_id": 1, "page": p, "text": ""} for p in (None, 3, 4)]
    assert benchmark.score_question(results, {1}, pages=[4])["first_rank"] == 3
    assert benchmark.score_question(results, {1})["first_rank"] == 1


@pytest.mark.parametrize(
    "content",
    [
        '{"question": "q"}',
        '[{"question": "q"}]',
        '[{"question": "q", "papers": ["doi:a", "doi:b"], "pages": [1]}]',
        "not json",
    ],
)
def test_benchmark_rejects_malformed_files(tmp_path, content):
    path = tmp_path / "q.json"
    path.write_text(content)
    with pytest.raises(ValueError):
        benchmark.load_questions(path)


def test_example_questions_file_is_valid():
    example = Path(__file__).parent.parent / "benchmark" / "questions.example.json"
    assert benchmark.load_questions(example) == json.loads(example.read_text())
