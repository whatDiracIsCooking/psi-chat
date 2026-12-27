"""Tests for MinerU conversion: Markdown cleanup, running the program, and the CLI around it."""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from psi_chat import cli as cli_module
from psi_chat.cli import cli
from psi_chat.graph.db import init_db
from psi_chat.ingest.mineru import MinerUError, clean_markdown, convert_pdf


class TestCleanMarkdown:
    def test_replaces_runs_of_images_with_one_marker(self):
        md = "Before\n\n![](data:image/png;base64,AAAA)\n\n![x](images/a.webp)\n\nAfter"
        assert clean_markdown(md) == "Before\n\n[image]\n\nAfter\n"

    def test_drops_bold_outside_math_only(self):
        assert clean_markdown("**We have** $A^{**}$ **here**") == "We have $A^{**}$ here\n"

    def test_tightens_math(self):
        md = r"$\chi _ { 2 i - 1 } ( \mathbf { x } )$"
        assert clean_markdown(md) == r"$\chi_{2 i - 1} ( \mathbf{x} )$" + "\n"

    @pytest.mark.parametrize(
        ("math", "expected"),
        [("$- 2. 4 3 9 7$", "$- 2.4397$"), ("$\\Psi _ { 1 2 }$", "$\\Psi_{12}$"), ("$1 , 2$", "$1 , 2$")],
    )
    def test_joins_split_numbers(self, math, expected):
        assert clean_markdown(math) == expected + "\n"

    def test_keeps_spaces_that_print(self):
        md = r"$x \text{ if } y \ {z}$"
        assert clean_markdown(md) == md + "\n"

    def test_leaves_prose_and_tables_alone(self):
        md = "a _ b { c }\n\n<table><tr><td>1 _ 2</td></tr></table>"
        assert clean_markdown(md) == md + "\n"


@pytest.fixture
def fake_mineru(tmp_path, monkeypatch):
    """A stand-in mineru-kit. Returns a function that sets what it writes and its exit code."""
    script = tmp_path / "mineru-kit"

    def set_behaviour(output="**Text** $a _ { 1 }$", code=0):
        script.write_text(
            f"#!{sys.executable}\n"
            "import os, sys\n"
            "args = sys.argv[1:]\n"
            "assert args[0] == 'parse' and os.environ['MINERU_TELEMETRY_DISABLED'] == '1'\n"
            f"open(args[args.index('-o') + 1], 'w').write({output!r})\n"
            f"sys.exit({code})\n"
        )
        script.chmod(0o755)

    set_behaviour()
    monkeypatch.setenv("PSI_MINERU_BIN", str(script))
    return set_behaviour


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / "paper.pdf"
    path.write_bytes(b"%PDF-1.4")
    return path


class TestConvertPdf:
    def test_returns_clean_text(self, fake_mineru, pdf):
        assert convert_pdf(pdf) == "Text $a_{1}$\n"

    def test_failure_raises(self, fake_mineru, pdf):
        fake_mineru(code=3)
        with pytest.raises(MinerUError, match="exit code 3"):
            convert_pdf(pdf)

    def test_images_alone_are_not_text(self, fake_mineru, pdf):
        fake_mineru(output="![](data:image/png;base64,AAAA)")
        with pytest.raises(MinerUError, match="no text"):
            convert_pdf(pdf)

    def test_missing_program(self, pdf, monkeypatch):
        monkeypatch.setenv("PSI_MINERU_BIN", "/nonexistent/mineru-kit")
        with pytest.raises(MinerUError, match="Install it"):
            convert_pdf(pdf)


class TestConvertCLI:
    def test_writes_txt_without_opening_a_library(self, fake_mineru, pdf):
        with patch.object(cli_module, "init_db") as mock_init:
            result = CliRunner().invoke(cli, ["convert", str(pdf)])
        assert result.exit_code == 0, result.output
        assert pdf.with_suffix(".txt").read_text() == "Text $a_{1}$\n"
        mock_init.assert_not_called()

    def test_keeps_existing_txt_unless_forced(self, fake_mineru, pdf):
        txt = pdf.with_suffix(".txt")
        txt.write_text("mine")
        assert "Skipping" in CliRunner().invoke(cli, ["convert", str(pdf)]).output
        assert txt.read_text() == "mine"
        CliRunner().invoke(cli, ["convert", "--force", str(pdf)])
        assert txt.read_text() == "Text $a_{1}$\n"

    def test_failure_exits_nonzero_and_writes_nothing(self, fake_mineru, pdf):
        fake_mineru(code=1)
        assert CliRunner().invoke(cli, ["convert", str(pdf)]).exit_code == 1
        assert not pdf.with_suffix(".txt").exists()


class TestIngestTextFile:
    @pytest.fixture
    def library(self, tmp_path, monkeypatch):
        for name, value in {
            "DATA_DIR": tmp_path,
            "TEXT_DIR": tmp_path / "texts",
            "SQLITE_PATH": tmp_path / "db" / "psi.db",
            "CHROMA_PATH": str(tmp_path / "chroma"),
        }.items():
            monkeypatch.setattr(cli_module, name, value)
        (tmp_path / "texts").mkdir()
        (tmp_path / "texts" / "1.txt").write_text("old text")
        db = init_db(tmp_path / "db" / "psi.db")
        db.execute(
            "INSERT INTO papers (id, title, source, pdf_path, ingested) "
            "VALUES (1, 'T', 'local', 'pdfs/t.pdf', 1)"
        )
        db.execute("INSERT INTO papers_fts(rowid, text) VALUES (1, 'old text')")
        db.commit()
        yield tmp_path, db
        db.close()

    def _run(self, path: Path):
        with patch("psi_chat.ingest.pipeline.embed_and_store", return_value=1) as embed:
            args = ["ingest", "paper", "1", "--text-file", str(path)]
            return CliRunner().invoke(cli, args), embed

    def test_replaces_text_and_index(self, library):
        root, db = library
        new = root / "new.txt"
        new.write_text("A new text about determinants, long enough to be kept as a chunk.")
        result, embed = self._run(new)
        assert result.exit_code == 0, result.output
        assert (root / "texts" / "1.txt").read_text() == new.read_text()
        assert embed.call_args[0][1] == [new.read_text()]
        assert [r["text"] for r in db.execute("SELECT text FROM papers_fts")] == [new.read_text()]
        assert db.execute("SELECT ingested FROM papers").fetchone()["ingested"] == 1

    @pytest.mark.parametrize("content", [b"  \n", b"\xff\xfe\x00bad"])
    def test_bad_file_leaves_the_paper_alone(self, library, content):
        root, db = library
        new = root / "new.txt"
        new.write_bytes(content)
        result, embed = self._run(new)
        assert result.exit_code == 1
        assert not embed.called
        assert (root / "texts" / "1.txt").read_text() == "old text"
        assert db.execute("SELECT text FROM papers_fts").fetchone()["text"] == "old text"

    def _run_mineru(self, *extra):
        with patch("psi_chat.ingest.pipeline.embed_and_store", return_value=1) as embed:
            args = ["ingest", "paper", "--mineru", "1", *extra]
            return CliRunner().invoke(cli, args), embed

    def test_mineru_converts_and_replaces_text(self, library, fake_mineru):
        root, _ = library
        (root / "pdfs").mkdir()
        (root / "pdfs" / "t.pdf").write_bytes(b"%PDF-1.4")
        result, embed = self._run_mineru()
        assert result.exit_code == 0, result.output
        assert embed.called
        assert (root / "texts" / "1.txt").read_text() == "Text $a_{1}$\n"

    @pytest.mark.parametrize("has_pdf", [True, False])
    def test_mineru_failure_leaves_the_paper_alone(self, library, fake_mineru, has_pdf):
        root, _ = library
        if has_pdf:
            (root / "pdfs").mkdir()
            (root / "pdfs" / "t.pdf").write_bytes(b"%PDF-1.4")
        fake_mineru(code=1)
        result, embed = self._run_mineru()
        assert result.exit_code == 1
        assert not embed.called
        assert (root / "texts" / "1.txt").read_text() == "old text"

    def test_mineru_and_text_file_conflict(self, library, fake_mineru):
        root, _ = library
        assert self._run_mineru("--text-file", str(root / "texts" / "1.txt"))[0].exit_code == 2
