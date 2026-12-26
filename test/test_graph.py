"""Tests for citation graph queries with a pre-populated 4-paper fixture."""

import json

import pytest

from psi_chat.graph.queries import (
    get_paper,
    find_paper,
    list_papers,
    get_citations,
    get_references,
    get_citation_graph,
    get_common_references,
    get_most_cited,
    add_tag,
    remove_tag,
    get_tags,
    search_fulltext,
    get_all_citation_edges,
)


@pytest.fixture
def populated_db(db):
    papers = [
        (1, "s2_1", "2301.00001", "10.1/a", "Paper A", json.dumps(["Author 1"]), "Abstract A", 2023),
        (2, "s2_2", "2301.00002", "10.1/b", "Paper B", json.dumps(["Author 2"]), "Abstract B", 2023),
        (3, "s2_3", "2301.00003", "10.1/c", "Paper C", json.dumps(["Author 3"]), "Abstract C", 2022),
        (4, "s2_4", "2301.00004", "10.1/d", "Paper D", json.dumps(["Author 4"]), "Abstract D", 2022),
    ]
    db.executemany(
        "INSERT INTO papers (id, s2_id, arxiv_id, doi, title, authors, abstract, year) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        papers,
    )
    edges = [(1, 3), (1, 4), (2, 3), (2, 4)]
    db.executemany(
        "INSERT INTO citations (citing_paper_id, cited_paper_id) VALUES (?, ?)", edges
    )
    db.commit()
    return db


def test_get_paper(populated_db):
    p = get_paper(populated_db, 1)
    assert p is not None
    assert p["title"] == "Paper A"
    assert p["authors"] == ["Author 1"]


def test_get_paper_not_found(populated_db):
    assert get_paper(populated_db, 999) is None


def test_find_paper_by_arxiv(populated_db):
    results = find_paper(populated_db, arxiv_id="2301.00001")
    assert len(results) == 1
    assert results[0]["title"] == "Paper A"


def test_find_paper_by_title(populated_db):
    results = find_paper(populated_db, title_search="Paper B")
    assert len(results) == 1


def test_list_papers(populated_db):
    all_papers = list_papers(populated_db)
    assert len(all_papers) == 4

    papers_2022 = list_papers(populated_db, year=2022)
    assert len(papers_2022) == 2


def test_get_citations(populated_db):
    citing = get_citations(populated_db, 3)
    ids = {p["id"] for p in citing}
    assert ids == {1, 2}


def test_get_references(populated_db):
    refs = get_references(populated_db, 1)
    ids = {p["id"] for p in refs}
    assert ids == {3, 4}


def test_get_citation_graph(populated_db):
    graph = get_citation_graph(populated_db, 1, depth=1)
    assert graph["center"]["id"] == 1
    node_ids = {n["id"] for n in graph["nodes"]}
    assert 3 in node_ids
    assert 4 in node_ids
    assert len(graph["edges"]) > 0


def test_get_common_references(populated_db):
    common = get_common_references(populated_db, 1, 2)
    ids = {p["id"] for p in common}
    assert ids == {3, 4}


def test_get_most_cited(populated_db):
    top = get_most_cited(populated_db, limit=2)
    assert len(top) == 2
    ids = {p["id"] for p in top}
    assert 3 in ids
    assert 4 in ids


# --- Tag tests ---


def test_add_tag(populated_db):
    add_tag(populated_db, 1, "quantum")
    tags = get_tags(populated_db, 1)
    assert tags == ["quantum"]


def test_add_duplicate_tag(populated_db):
    add_tag(populated_db, 1, "quantum")
    add_tag(populated_db, 1, "quantum")
    tags = get_tags(populated_db, 1)
    assert tags == ["quantum"]


def test_multiple_tags(populated_db):
    add_tag(populated_db, 1, "quantum")
    add_tag(populated_db, 1, "ai")
    tags = get_tags(populated_db, 1)
    assert tags == ["ai", "quantum"]


def test_remove_tag(populated_db):
    add_tag(populated_db, 1, "quantum")
    removed = remove_tag(populated_db, 1, "quantum")
    assert removed is True
    assert get_tags(populated_db, 1) == []


def test_remove_nonexistent_tag(populated_db):
    removed = remove_tag(populated_db, 1, "nope")
    assert removed is False


def test_list_papers_by_tag(populated_db):
    add_tag(populated_db, 1, "quantum")
    add_tag(populated_db, 3, "quantum")

    results = list_papers(populated_db, tag="quantum")
    ids = {p["id"] for p in results}
    assert ids == {1, 3}

    results = list_papers(populated_db, tag="nonexistent")
    assert len(results) == 0


def test_list_papers_by_tag_and_year(populated_db):
    add_tag(populated_db, 1, "quantum")
    add_tag(populated_db, 3, "quantum")

    results = list_papers(populated_db, tag="quantum", year=2023)
    assert len(results) == 1
    assert results[0]["id"] == 1


# --- FTS5 tests ---


def test_search_fulltext(populated_db):
    populated_db.execute(
        "INSERT INTO papers_fts(rowid, text) VALUES (?, ?)",
        (1, "quantum computing is the future of computation"),
    )
    populated_db.execute(
        "INSERT INTO papers_fts(rowid, text) VALUES (?, ?)",
        (2, "classical algorithms for sorting and searching"),
    )
    populated_db.commit()

    results = search_fulltext(populated_db, "quantum")
    assert len(results) == 1
    assert results[0]["id"] == 1
    assert "snippet" in results[0]


def test_search_fulltext_no_results(populated_db):
    populated_db.execute(
        "INSERT INTO papers_fts(rowid, text) VALUES (?, ?)",
        (1, "nothing relevant here"),
    )
    populated_db.commit()

    results = search_fulltext(populated_db, "quantum")
    assert len(results) == 0


def test_search_fulltext_multiple_matches(populated_db):
    populated_db.execute(
        "INSERT INTO papers_fts(rowid, text) VALUES (?, ?)",
        (1, "quantum computing with neural networks"),
    )
    populated_db.execute(
        "INSERT INTO papers_fts(rowid, text) VALUES (?, ?)",
        (2, "quantum error correction codes"),
    )
    populated_db.commit()

    results = search_fulltext(populated_db, "quantum")
    assert len(results) == 2


def test_search_fulltext_snippet_markers(populated_db):
    populated_db.execute(
        "INSERT INTO papers_fts(rowid, text) VALUES (?, ?)",
        (1, "the quantum state of a photon determines its behavior"),
    )
    populated_db.commit()

    results = search_fulltext(populated_db, "quantum")
    assert len(results) == 1
    snippet = results[0]["snippet"]
    assert ">>>" in snippet
    assert "<<<" in snippet


# --- Citation edge export tests ---


def test_get_all_citation_edges(populated_db):
    data = get_all_citation_edges(populated_db)
    assert len(data["edges"]) == 4
    node_ids = {n["id"] for n in data["nodes"]}
    assert node_ids == {1, 2, 3, 4}


def test_get_all_citation_edges_empty(db):
    data = get_all_citation_edges(db)
    assert data["nodes"] == []
    assert data["edges"] == []


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Hartree-Fock", {1}),
        ('"Hartree-Fock"', {1}),
        ("Hartree-Fock OR sorting", {1, 2}),
        ('"density matrix" Hartree-Fock', {1}),
        ("Hartree-Fock AND", set()),
        ('"Hartree-Fock', {1}),
        ("sort*", {2}),
        ("matrix NOT sorting", {1}),
        ("-", set()),
        ("", set()),
    ],
)
def test_search_fulltext_punctuation_and_operators(populated_db, query, expected):
    populated_db.executemany(
        "INSERT INTO papers_fts(rowid, text) VALUES (?, ?)",
        [
            (1, "the Hartree\u2013Fock density matrix"),
            (2, "sorting a matrix; Fock was not here, nor was Hartree"),
        ],
    )
    populated_db.commit()

    assert {r["id"] for r in search_fulltext(populated_db, query)} == expected
