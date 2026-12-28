"""Tests for PDF identification and how import, add and link-all use it."""

from unittest.mock import AsyncMock, patch

import pymupdf
import pytest
from click.testing import CliRunner

from psi_chat import cli as cli_module
from psi_chat.cli import cli
from psi_chat.graph.db import init_db
from psi_chat.ingest.identify import find_identifiers, is_supplement, title_matches

TITLE = "Fast Gaussian Integrals on Graphics Processors"
DOI = "10.1021/acs.jctc.0c00768"


@pytest.mark.parametrize(
    ("pages", "arxiv_id", "doi"),
    [
        (["arXiv:2301.00774v3  [cs.LG]  2 Jan 2023"], "2301.00774", ""),
        (["arXiv:math/0612264v3 [math.NA] 28 Aug 2007"], "math/0612264", ""),
        (["arXiv:2504.08009v3 [cs.MS] 1 May 2025\n10.1177/ToBeAssigned"], "2504.08009", ""),
        (["as shown in arXiv:2301.00774 and elsewhere"], "", ""),
        (["10.1177/ToBeAssigned"], "", ""),
        ([f"https://doi.org/{DOI}.\n{DOI.upper()}"], "", DOI),
        (["(doi:10.1016/S0021-9991(03)00001-2)"], "", "10.1016/S0021-9991(03)00001-2"),
        (["10.1063/1.3116784\x04"], "", "10.1063/1.3116784"),
        (["cover page", f"doi {DOI}"], "", DOI),
        (["10.1/short 10.1021/one 10.1021/two", "10.1021/three"], "", ""),
        ([], "", ""),
    ],
)
def test_find_identifiers(pages, arxiv_id, doi):
    assert find_identifiers(pages) == {"arxiv_id": arxiv_id, "doi": doi}


def test_title_matches():
    pages = ["J. Chem.\nFast Gaussian Integrals on\nGraphics Processors\nA. Author"]
    assert title_matches("Fast Gaussian integrals on graphics processors.", "", pages)
    assert not title_matches("Fast Gaussian Integrals on Graphics Processors. 2. Forces", "", pages)
    assert title_matches("Efficient methods", "Efﬁcient methods", [])
    assert not title_matches("", "", pages)


@pytest.mark.parametrize(
    ("title", "stem", "expected"),
    [
        ("Supporting Information: A Paper", "x", True),
        ("A Paper", "ct5c02079_si_001", True),
        ("A Paper", "234104_1_si", True),
        ("Support Vector Machines", "support-vector-machines", False),
        ("Silicon Basis Sets", "silicon", False),
        ("A Paper", "defects-in-si-nanocrystals", False),
    ],
)
def test_is_supplement(title, stem, expected):
    assert is_supplement(title, stem) is expected


def make_pdf(path, title=TITLE, note=f"https://doi.org/{DOI}", body="Body"):
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((40, 80), title, fontsize=18)
    page.insert_text((40, 120), note, fontsize=9)
    page.insert_text((40, 160), body, fontsize=9)
    doc.save(str(path))
    doc.close()
    return path


def s2_paper(title=TITLE, s2_id="s2a", doi=DOI, arxiv_id=""):
    return {
        "s2_id": s2_id, "arxiv_id": arxiv_id, "doi": doi, "title": title,
        "authors": ["Ada Author"], "abstract": "", "year": 2020,
        "provider": "Semantic Scholar",
    }


@pytest.fixture
def lib(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setattr(cli_module, "DATA_DIR", data)
    monkeypatch.setattr(cli_module, "PDF_DIR", data / "pdfs")
    monkeypatch.setattr(cli_module, "SQLITE_PATH", data / "db" / "psi.db")
    db = init_db(data / "db" / "psi.db")
    yield db
    db.close()


@pytest.fixture
def s2():
    """Mock Semantic Scholar: nothing is found, there or elsewhere, unless a test says so."""
    base = "psi_chat.downloader"
    with (
        patch(f"{base}.metadata.fetch_arxiv_metadata", AsyncMock(return_value=None)),
        patch(f"{base}.metadata.fetch_crossref_work", AsyncMock(return_value=None)),
        patch(f"{base}.crossref.search_crossref_by_title", AsyncMock(return_value=[])),
        patch(f"{base}.metadata.fetch_s2_paper", AsyncMock(return_value=None)) as fetch,
        patch(f"{base}.semantic_scholar.search_s2_by_title", AsyncMock(return_value=None)) as search,
    ):
        yield fetch, search


@pytest.fixture
def crossref(s2):
    """Mock Crossref on top of `s2`: (fetch by DOI, search by title)."""
    from psi_chat.downloader import crossref, metadata

    return metadata.fetch_crossref_work, crossref.search_crossref_by_title


def crossref_paper(**changes):
    return s2_paper(s2_id=None) | {"provider": "Crossref"} | changes


def run(*args):
    result = CliRunner().invoke(cli, [str(a) for a in args])
    assert result.exit_code == 0, result.output
    return result.output


def import_pdf(path, *args):
    return run("import-local", path, "--no-ingest", *args)


def rows(db):
    return [dict(r) for r in db.execute("SELECT * FROM papers ORDER BY id")]


def test_import_links_by_doi(lib, s2, tmp_path):
    fetch, search = s2
    fetch.return_value = s2_paper()
    assert "Linked to Semantic Scholar: s2a" in import_pdf(make_pdf(tmp_path / "a.pdf"))
    assert fetch.call_args.args == (f"DOI:{DOI}",)
    search.assert_not_called()
    assert (rows(lib)[0]["s2_id"], rows(lib)[0]["year"]) == ("s2a", 2020)


def test_import_no_link_still_records_doi(lib, s2, tmp_path):
    import_pdf(make_pdf(tmp_path / "a.pdf"), "--no-link")
    s2[0].assert_not_called()
    assert (rows(lib)[0]["doi"], rows(lib)[0]["arxiv_id"]) == (DOI, None)


def test_import_drops_identifier_of_cited_paper(lib, s2, tmp_path):
    s2[0].return_value = s2_paper(title="A Completely Different Cited Paper")
    assert "belongs to another paper" in import_pdf(make_pdf(tmp_path / "a.pdf"))
    assert (rows(lib)[0]["doi"], rows(lib)[0]["s2_id"]) == (None, None)


def test_import_rejects_wrong_title_search_hit(lib, s2, tmp_path):
    s2[1].return_value = s2_paper(title="Unrelated Top Search Result")
    assert "No match found" in import_pdf(make_pdf(tmp_path / "a.pdf", note="none"))
    assert rows(lib)[0]["s2_id"] is None


@pytest.mark.parametrize(("printed", "linked"), [("Ada Author", "s2a"), ("Bo Other", None)])
def test_title_search_hit_needs_a_printed_author(lib, s2, tmp_path, printed, linked):
    s2[1].return_value = s2_paper()  # e.g. a review of a book, under the book's title
    import_pdf(make_pdf(tmp_path / "a.pdf", note="none", body=printed))
    assert rows(lib)[0]["s2_id"] == linked


def test_supplement_is_kept_but_not_linked(lib, s2, tmp_path):
    import_pdf(make_pdf(tmp_path / "a.pdf"), "--no-link")
    out = import_pdf(make_pdf(tmp_path / "a_si.pdf", title=f"Supporting Information: {TITLE}"))
    assert "Supplement: not linked" in out
    assert len(rows(lib)) == 2
    assert rows(lib)[1]["doi"] is None
    s2[0].assert_not_called()


def test_renamed_copy_is_skipped_even_without_stored_hash(lib, s2, tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", note="none")
    import_pdf(pdf)
    lib.execute("UPDATE papers SET pdf_sha256 = NULL")  # as imported by an older version
    lib.commit()
    assert "#1: same file)" in import_pdf(pdf.rename(tmp_path / "renamed.pdf"))
    assert len(rows(lib)) == 1


def test_same_doi_different_file_is_skipped(lib, s2, tmp_path):
    import_pdf(make_pdf(tmp_path / "a.pdf"))
    out = import_pdf(make_pdf(tmp_path / "b.pdf", body="Reprint", note=f"doi:{DOI.upper()}"))
    assert "same paper" in out
    assert len(rows(lib)) == 1


def test_paper_citing_a_library_doi_is_not_a_duplicate(lib, s2, tmp_path):
    import_pdf(make_pdf(tmp_path / "a.pdf"))
    import_pdf(make_pdf(tmp_path / "b.pdf", title="Comment About Another Subject"), "--no-link")
    assert len(rows(lib)) == 2


def test_name_suffix_and_name_clash_are_not_duplicates(lib, s2, tmp_path):
    for i, name in enumerate(["x/mypaper.pdf", "x/paper.pdf", "y/paper.pdf"]):
        import_pdf(make_pdf(tmp_path / name, note="none", body=f"Body {i}"))
    paths = [r["pdf_path"] for r in rows(lib)]
    assert paths == ["pdfs/mypaper.pdf", "pdfs/paper.pdf", "pdfs/paper-2.pdf"]
    assert (cli_module.DATA_DIR / paths[2]).read_bytes() == (tmp_path / "y/paper.pdf").read_bytes()


def test_missing_library_file_falls_back_to_name(lib, s2, tmp_path):
    lib.execute("INSERT INTO papers (title, pdf_path) VALUES ('Old', 'pdfs/a.pdf')")
    lib.commit()
    assert "same file name" in import_pdf(make_pdf(tmp_path / "a.pdf"))


def test_link_all_reads_identifier_from_pdf(lib, s2, tmp_path):
    import_pdf(make_pdf(tmp_path / "a.pdf"), "--no-link")
    lib.execute("UPDATE papers SET doi = NULL")  # as imported by an older version
    lib.commit()
    s2[0].return_value = s2_paper()
    assert "Linked 1/1" in run("papers", "link-all")
    assert (rows(lib)[0]["doi"], rows(lib)[0]["s2_id"]) == (DOI, "s2a")


def test_link_all_reports_paper_already_linked(lib, s2, tmp_path):
    import_pdf(make_pdf(tmp_path / "a.pdf"), "--no-link")
    lib.execute("INSERT INTO papers (title, s2_id) VALUES ('Other', 's2a')")
    lib.commit()
    s2[0].return_value = s2_paper()
    assert "not linked, #2 already is" in run("papers", "link-all")
    assert rows(lib)[0]["s2_id"] is None


@pytest.mark.parametrize(("source", "kept"), [("local", None), ("doi", DOI)])
def test_link_all_drops_only_guessed_identifiers(lib, s2, source, kept):
    pdf = make_pdf(cli_module.DATA_DIR / "pdfs" / "a.pdf")
    lib.execute(
        "INSERT INTO papers (title, doi, source, pdf_path) VALUES (?, ?, ?, ?)",
        (TITLE, DOI, source, f"pdfs/{pdf.name}"),
    )
    lib.commit()
    s2[0].return_value = s2_paper(title="A Completely Different Cited Paper")
    run("papers", "link-all")
    assert rows(lib)[0]["doi"] == kept


def test_add_updates_local_paper_and_keeps_its_pdf(lib, s2, tmp_path):
    import_pdf(make_pdf(tmp_path / "a.pdf"), "--no-link")
    preprint = make_pdf(cli_module.PDF_DIR / "2301.00774.pdf", body="Preprint")
    found = s2_paper(doi=DOI.upper(), arxiv_id="2301.00774")
    found |= {"pdf_path": str(preprint), "source": "arxiv"}
    with patch("psi_chat.downloader.resolve.resolve_and_download", AsyncMock(return_value=found)):
        assert "Updated paper #1" in run("add", "arxiv:2301.00774", "--no-ingest")
    assert not preprint.exists()  # the unused download is not left behind
    (paper,) = rows(lib)
    assert (paper["pdf_path"], paper["arxiv_id"], paper["s2_id"]) == (
        "pdfs/a.pdf", "2301.00774", "s2a",
    )


def test_crossref_match_needs_no_s2(lib, s2, crossref, tmp_path):
    crossref[0].return_value = crossref_paper()
    assert f"Linked to Crossref: {DOI}" in import_pdf(make_pdf(tmp_path / "a.pdf"))
    s2[0].assert_not_called()
    (paper,) = rows(lib)
    assert (paper["authors"], paper["year"], paper["s2_id"]) == ('["Ada Author"]', 2020, None)
    assert "already have metadata" in run("papers", "link-all")


def test_crossref_search_uses_first_hit_that_fits(lib, s2, crossref, tmp_path):
    crossref[1].return_value = [
        crossref_paper(title=f"Perspective on {TITLE}", doi="10.1/perspective"),
        crossref_paper(authors=["Re Viewer"], doi="10.1/review"),
        crossref_paper(title=f"{TITLE}: Not Printed", main_title=TITLE),
    ]
    import_pdf(make_pdf(tmp_path / "a.pdf", note="none", body="Ada Author"))
    assert rows(lib)[0]["doi"] == DOI
    s2[1].assert_not_called()


def test_failed_identifier_lookup_still_tries_the_title(lib, s2, crossref, tmp_path):
    s2[0].side_effect = RuntimeError("rate limited")
    crossref[1].return_value = [crossref_paper()]
    out = import_pdf(make_pdf(tmp_path / "a.pdf", body="Ada Author"))
    assert "Linked to Crossref" in out


def test_match_for_another_papers_doi_is_not_linked(lib, s2, crossref, tmp_path):
    lib.execute("INSERT INTO papers (title, doi) VALUES ('Other', ?)", (DOI.upper(),))
    lib.commit()
    crossref[1].return_value = [crossref_paper()]
    out = import_pdf(make_pdf(tmp_path / "a.pdf", note="none", body="Ada Author"))
    assert "Not linked: #1 is already linked" in out
    assert rows(lib)[1]["doi"] is None


def test_update_prefers_doi_and_keeps_what_crossref_lacks(lib, s2, crossref):
    lib.execute(
        "INSERT INTO papers (title, doi, arxiv_id, s2_id, abstract, authors) "
        "VALUES ('Old', ?, '2301.00774', 's2a', 'Kept', '[\"Kept\"]')", (DOI,)
    )
    lib.commit()
    crossref[0].return_value = crossref_paper(authors=[])
    run("papers", "update", 1)
    (paper,) = rows(lib)
    assert (paper["title"], paper["s2_id"]) == (TITLE, "s2a")
    assert (paper["abstract"], paper["authors"]) == ("Kept", '["Kept"]')


def test_link_clears_the_previous_s2_id(lib, s2, crossref):
    lib.execute("INSERT INTO papers (title, s2_id) VALUES ('Wrong', 'other')")
    lib.commit()
    crossref[0].return_value = crossref_paper()
    assert "Linked paper #1 to Crossref" in run("papers", "link", 1, f"doi:{DOI}")
    assert (rows(lib)[0]["title"], rows(lib)[0]["s2_id"]) == (TITLE, None)
