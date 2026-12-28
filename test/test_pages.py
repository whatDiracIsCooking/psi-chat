"""Tests for finding the PDF page of each passage."""

from unittest.mock import patch

import pymupdf
import pytest
from click.testing import CliRunner

from psi_chat import cli as cli_module
from psi_chat.graph.chunks import index_chunks
from psi_chat.graph.db import init_db
from psi_chat.ingest import extract
from psi_chat.ingest.pages import locate_chunks
from psi_chat.ingest.pipeline import find_pages, ingest_paper

PAGES = [
    "The density matrix is transferred to global memory before the main loop starts.",
    "Intruder states appear when a denominator of the expan-\nsion is close to zero.",
    "We compare the timings of both algorithms on three different graphics cards.",
]


def test_layout_and_markup_do_not_matter():
    chunks = [
        "the density matrix is transferred to GLOBAL memory",
        "Intruder states appear when a denominator of the expansion $x_{i}$ is close to zero.",
        "**We** compare the timings of <b>both</b> algorithms on three different graphics cards",
    ]
    assert locate_chunks(chunks, PAGES) == [1, 2, 3]


def test_chunk_across_a_break_gets_the_page_with_most_of_it():
    chunk = PAGES[0][-30:] + "\n\n" + PAGES[1]
    assert locate_chunks([chunk], PAGES) == [2]


def test_unmatched_chunk_is_placed_only_between_agreeing_neighbours():
    first, second = PAGES[0][:40], PAGES[0][40:]
    equation = "$$\nE = mc^{2}\n$$"
    assert locate_chunks([first, equation, second], PAGES) == [1, 1, 1]
    assert locate_chunks([PAGES[0], equation, PAGES[1]], PAGES) == [1, None, 2]


def test_repeated_text_follows_document_order():
    repeated = "Results are reported in the table below for every molecule."
    pages = [repeated, PAGES[1], repeated]
    assert locate_chunks([repeated, PAGES[1], repeated], pages) == [1, 2, 3]


def test_text_found_on_many_pages_is_not_placed():
    footer = "Downloaded from the publisher under the applicable licence terms"
    assert locate_chunks([footer], [f"{footer} {page}" for page in PAGES]) == [None]


def test_no_pages():
    assert locate_chunks(["some text"], []) == [None]


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / "paper.pdf"
    with pymupdf.open() as doc:
        for text in PAGES:
            doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 500, 700), text)
        doc.save(str(path))
    return path


def test_unreadable_pdf_gives_no_pages(tmp_path):
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf")
    assert find_pages(["text"], broken) == [None]
    assert find_pages(["text"], tmp_path / "absent.pdf") == [None]


def _pages_in(db):
    return [r["page"] for r in db.execute("SELECT page FROM chunks ORDER BY chunk_index")]


@pytest.mark.parametrize("supplied_text", [None, "\n\n".join(PAGES)])
def test_ingest_stores_pages(db, pdf, tmp_path, supplied_text):
    db.execute("INSERT INTO papers (id, title) VALUES (1, 'Paper')")
    if supplied_text:
        (tmp_path / "1.txt").write_text(supplied_text)
    with (
        patch("psi_chat.ingest.pipeline.embed_and_store", return_value=3),
        patch("psi_chat.ingest.pipeline.chunk_text", side_effect=lambda t: t.split("\n\n")),
    ):
        ingest_paper(1, pdf, tmp_path, "unused", {}, db_conn=db)
    assert _pages_in(db) == [1, 2, 3]


def test_ingest_pages_command(pdf, tmp_path, monkeypatch):
    db_path = tmp_path / "psi.db"
    monkeypatch.setattr(cli_module, "SQLITE_PATH", db_path)
    monkeypatch.setattr(cli_module, "CHROMA_PATH", str(tmp_path / "chroma"))
    db = init_db(db_path)
    db.execute("INSERT INTO papers (id, title, pdf_path) VALUES (1, 'Paper', ?)", (str(pdf),))
    index_chunks(db, 1, dict(enumerate(PAGES)))

    result = CliRunner().invoke(cli_module.cli, ["ingest", "pages"])
    assert "#1: 3/3 passages" in result.output
    assert _pages_in(db) == [1, 2, 3]
    result = CliRunner().invoke(cli_module.cli, ["ingest", "pages"])
    assert "0 of 0 papers" in result.output


def test_database_from_before_page_numbers_is_upgraded(tmp_path):
    db = init_db(tmp_path / "psi.db")
    db.execute("ALTER TABLE chunks DROP COLUMN page")
    db.close()
    db = init_db(tmp_path / "psi.db")
    assert "page" in {r["name"] for r in db.execute("PRAGMA table_info(chunks)")}


def test_garbled_text_layer_is_read_with_ocr(pdf):
    assert not extract._needs_ocr(PAGES[0])
    assert extract._needs_ocr("\x07\x03\x08\t\x0b\x10 \x05" * 20)
    with (
        patch.object(extract, "_needs_ocr", side_effect=[False, True, True]),
        patch.object(extract, "_ocr_page", side_effect=["from OCR", None]),
    ):
        pages = extract.extract_pages(pdf)
    assert pages[1] == "from OCR"
    assert "timings" in pages[2]  # kept when OCR fails
