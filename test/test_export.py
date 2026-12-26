"""Tests for BibTeX and DOT export functions."""

from psi_chat.export import to_bibtex, to_dot


class TestToBibtex:
    def test_single_article_with_doi(self):
        papers = [
            {
                "title": "Quantum Computing",
                "authors": ["Alice Smith", "Bob Jones"],
                "year": 2023,
                "doi": "10.1234/test",
                "arxiv_id": "2301.00001",
                "abstract": "An abstract.",
            }
        ]
        bib = to_bibtex(papers)
        assert "@article{smith2023," in bib
        assert "title = {Quantum Computing}" in bib
        assert "author = {Alice Smith and Bob Jones}" in bib
        assert "year = {2023}" in bib
        assert "doi = {10.1234/test}" in bib
        assert "eprint = {2301.00001}" in bib
        assert "archiveprefix = {arXiv}" in bib
        assert "abstract = {An abstract.}" in bib

    def test_misc_without_doi(self):
        papers = [{"title": "No DOI Paper", "authors": ["Jane Doe"], "year": 2022}]
        bib = to_bibtex(papers)
        assert "@misc{doe2022," in bib
        assert "doi" not in bib

    def test_missing_authors(self):
        papers = [{"title": "Orphan Paper", "year": 2021}]
        bib = to_bibtex(papers)
        assert "@misc{unknown2021," in bib
        assert "author" not in bib

    def test_missing_year(self):
        papers = [{"title": "Timeless", "authors": ["Eve"]}]
        bib = to_bibtex(papers)
        assert "unknownnd" in bib or "evend" in bib
        assert "year" not in bib.split("title")[0]

    def test_duplicate_cite_keys_get_suffix(self):
        papers = [
            {"title": "Paper A", "authors": ["Smith"], "year": 2023},
            {"title": "Paper B", "authors": ["Smith"], "year": 2023},
        ]
        bib = to_bibtex(papers)
        assert "@misc{smith2023," in bib
        assert "@misc{smith2023b," in bib

    def test_special_characters_escaped(self):
        papers = [{"title": "A & B: 100% #1", "authors": ["O'Brien"], "year": 2020}]
        bib = to_bibtex(papers)
        assert "A \\& B: 100\\% \\#1" in bib

    def test_empty_list(self):
        assert to_bibtex([]) == ""

    def test_authors_as_string(self):
        papers = [{"title": "Test", "authors": "Single Author", "year": 2020}]
        bib = to_bibtex(papers)
        assert "author = {Single Author}" in bib

    def test_arxiv_only_no_doi(self):
        papers = [{"title": "ArXiv Paper", "authors": ["A"], "year": 2023, "arxiv_id": "2301.99999"}]
        bib = to_bibtex(papers)
        assert "@misc{" in bib
        assert "eprint = {2301.99999}" in bib

    def test_multiple_papers(self):
        papers = [
            {"title": "First", "authors": ["A"], "year": 2020, "doi": "10.1/a"},
            {"title": "Second", "authors": ["B"], "year": 2021},
        ]
        bib = to_bibtex(papers)
        assert bib.count("@") == 2
        assert "@article{a2020," in bib
        assert "@misc{b2021," in bib


class TestToDot:
    def test_basic_graph(self):
        nodes = [
            {"id": 1, "title": "Paper A", "year": 2023},
            {"id": 2, "title": "Paper B", "year": 2022},
        ]
        edges = [{"from": 1, "to": 2}]
        dot = to_dot(nodes, edges)
        assert "digraph citations {" in dot
        assert '1 [label="Paper A (2023)"]' in dot
        assert '2 [label="Paper B (2022)"]' in dot
        assert "1 -> 2;" in dot

    def test_long_title_truncated(self):
        nodes = [{"id": 1, "title": "A" * 100, "year": 2023}]
        dot = to_dot(nodes, [])
        assert "..." in dot
        assert len([line for line in dot.split("\n") if "label" in line][0]) < 200

    def test_empty_graph(self):
        dot = to_dot([], [])
        assert "digraph citations {" in dot
        assert "}" in dot

    def test_missing_year(self):
        nodes = [{"id": 1, "title": "Paper", "year": None}]
        dot = to_dot(nodes, [])
        assert '1 [label="Paper (?)"]' in dot

    def test_title_with_quotes_escaped(self):
        nodes = [{"id": 1, "title": 'Say "hello"', "year": 2023}]
        dot = to_dot(nodes, [])
        assert '\\"hello\\"' in dot
