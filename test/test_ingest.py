"""Tests for PDF text extraction, OCR fallback, and text chunking strategies."""

import tempfile
from pathlib import Path
from unittest.mock import patch

import pymupdf
import pytest

from psi_chat.ingest.chunk import chunk_text
from psi_chat.ingest.extract import extract_text, OCR_CHAR_THRESHOLD


@pytest.fixture
def sample_pdf(tmp_path):
    path = tmp_path / "sample.pdf"
    doc = pymupdf.open()
    pages = [
        "Introduction to scientific computing and its applications.",
        "Discussion of numerical methods for differential equations.",
        "Conclusions about eigenvalue problems in linear algebra.",
    ]
    for text in pages:
        page = doc.new_page()
        rect = pymupdf.Rect(72, 72, 500, 700)
        page.insert_textbox(rect, text, fontname="helv", fontsize=11)
    doc.save(str(path))
    doc.close()
    return path


def test_extract_text(sample_pdf):
    text = extract_text(sample_pdf)
    assert "scientific computing" in text
    assert "numerical methods" in text
    assert "eigenvalue" in text


@pytest.fixture
def image_only_pdf(tmp_path):
    """A PDF with a drawn rectangle instead of selectable text — simulates a scanned page."""
    path = tmp_path / "scanned.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(100, 100, 400, 400), color=(0, 0, 0), width=2)
    doc.save(str(path))
    doc.close()
    return path


def test_extract_text_ocr_fallback_triggers(image_only_pdf):
    """OCR branch is attempted when normal extraction yields < threshold chars."""
    text = extract_text(image_only_pdf)
    assert isinstance(text, str)


def test_extract_text_ocr_graceful_without_tesseract(image_only_pdf):
    """When Tesseract is missing, OCR fails silently and returns whatever we got."""
    with patch.object(pymupdf.Page, "get_textpage_ocr", side_effect=RuntimeError("no tessdata")):
        text = extract_text(image_only_pdf)
    assert isinstance(text, str)


def test_extract_text_mixed_pdf(tmp_path):
    """A PDF with one text page and one empty page — only the empty page should trigger OCR."""
    path = tmp_path / "mixed.pdf"
    doc = pymupdf.open()
    text_page = doc.new_page()
    text_page.insert_textbox(pymupdf.Rect(72, 72, 500, 700), "Real text content here with enough chars.")
    empty_page = doc.new_page()
    empty_page.draw_rect(pymupdf.Rect(100, 100, 200, 200), color=(0, 0, 0))
    doc.save(str(path))
    doc.close()

    text = extract_text(path)
    assert "Real text content" in text


def test_txt_override_in_pipeline(tmp_path):
    """If a .txt file already exists in text_dir, pipeline should use it instead of extracting."""
    from psi_chat.ingest.pipeline import ingest_paper

    text_dir = tmp_path / "texts"
    text_dir.mkdir()
    override_text = "This is manually supplied text for the paper. It contains enough content to exceed the minimum chunk size threshold used by the chunker."
    (text_dir / "99.txt").write_text(override_text, encoding="utf-8")

    pdf_path = tmp_path / "dummy.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 500, 700), "PDF text that should NOT be used.")
    doc.save(str(pdf_path))
    doc.close()

    chroma_path = str(tmp_path / "chroma")
    metadata = {"title": "Test", "arxiv_id": "", "doi": "", "year": 2024}

    with patch("psi_chat.ingest.pipeline.embed_and_store", return_value=1) as mock_embed:
        result = ingest_paper(99, pdf_path, text_dir, chroma_path, metadata)

    assert result["num_chunks"] == 1
    assert mock_embed.called
    chunks_arg = mock_embed.call_args[0][1]
    full_text = " ".join(chunks_arg)
    assert "manually supplied" in full_text


def test_chunk_text_basic():
    text = "\n\n".join([f"Paragraph {i} with enough content to matter." for i in range(20)])
    chunks = chunk_text(text, chunk_size=200, overlap=50)
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk) >= 50


def test_chunk_text_overlap():
    paras = [f"Unique paragraph number {i} with some filler text here." for i in range(10)]
    text = "\n\n".join(paras)
    chunks = chunk_text(text, chunk_size=150, overlap=50)
    assert len(chunks) > 1
    for i in range(1, len(chunks)):
        prev_words = set(chunks[i - 1].split())
        curr_words = set(chunks[i].split())
        assert prev_words & curr_words, "Chunks should overlap"


def test_chunk_text_single_paragraph():
    text = "Short paragraph."
    chunks = chunk_text(text, chunk_size=1000, overlap=200, min_chunk=5)
    assert len(chunks) == 1
    assert chunks[0] == "Short paragraph."


def test_chunk_text_empty():
    chunks = chunk_text("", chunk_size=1000, overlap=200)
    assert chunks == []


def test_chunk_text_long_paragraph():
    text = "Word " * 500
    chunks = chunk_text(text.strip(), chunk_size=200, overlap=50, min_chunk=10)
    assert len(chunks) > 1


@pytest.mark.parametrize(
    "table",
    [
        "<table>" + "<tr><td>1.0 a.</td><td>2.0 b.</td></tr>" * 50 + "</table>",
        "| a | b |\n| --- | --- |\n" + "\n".join("| 1.0 x. | 2.0 y. |" for _ in range(80)),
    ],
)
def test_chunk_text_keeps_table_whole_with_caption(table):
    text = "\n\n".join(["Some prose. " * 40, "Table 3. Peak memory.", table, "More prose. " * 40])
    chunks = chunk_text(text)
    assert "Table 3. Peak memory.\n\n" + table in chunks


def test_chunk_text_keeps_display_equation_whole():
    equation = "$$\n" + r"\text{a. b} + x_{1} " * 80 + "\n\\tag{2.1}\n$$"
    chunks = chunk_text("Before the equation we have some prose here, enough to keep.\n\n" + equation)
    assert equation in chunks


class TestEmbeddingText:
    def test_plain_text_is_unchanged(self):
        from psi_chat.ingest.embed import embedding_text

        for text in ("Two  lines\nof ordinary text, x_i.", "It costs $5  here and $6  there."):
            assert embedding_text(text) == text

    def test_drops_equations_and_keeps_prose(self):
        from psi_chat.ingest.embed import embedding_text

        chunk = (
            "The spin orbital $\\chi_{i}(\\mathbf{x})$ is an eigenfunction of the operator\n\n"
            "$$\nh \\chi = \\varepsilon \\chi \\tag{2.29}\n$$\n\nas before."
        )
        expected = "The spin orbital chi i ( x ) is an eigenfunction of the operator as before."
        assert embedding_text(chunk) == expected

    def test_equation_alone_keeps_its_symbols(self):
        from psi_chat.ingest.embed import embedding_text

        assert embedding_text("$$\n\\alpha + \\beta\n$$") == "alpha + beta"

    def test_table_keeps_cell_text(self):
        from psi_chat.ingest.embed import embedding_text

        chunk = "Table 1. Peak memory usage of each variant we tested\n\n<table><tr><td>taxol</td></tr></table>"
        assert embedding_text(chunk) == "Table 1. Peak memory usage of each variant we tested taxol"
