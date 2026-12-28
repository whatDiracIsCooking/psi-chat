"""Tests for CLI commands: batch add file parsing, papers update, sync, etc."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from click.testing import CliRunner

from psi_chat.cli import cli, _read_id_file


class TestReadIdFile:
    def test_reads_identifiers(self, tmp_path):
        f = tmp_path / "ids.txt"
        f.write_text("arxiv:2301.00001\ndoi:10.1/test\ns2:abc123\n")
        result = _read_id_file(str(f))
        assert result == ["arxiv:2301.00001", "doi:10.1/test", "s2:abc123"]

    def test_skips_blank_lines(self, tmp_path):
        f = tmp_path / "ids.txt"
        f.write_text("arxiv:2301.00001\n\n\ndoi:10.1/test\n")
        result = _read_id_file(str(f))
        assert result == ["arxiv:2301.00001", "doi:10.1/test"]

    def test_skips_comments(self, tmp_path):
        f = tmp_path / "ids.txt"
        f.write_text("# these are papers\narxiv:2301.00001\n# another comment\ndoi:10.1/test\n")
        result = _read_id_file(str(f))
        assert result == ["arxiv:2301.00001", "doi:10.1/test"]

    def test_strips_whitespace(self, tmp_path):
        f = tmp_path / "ids.txt"
        f.write_text("  arxiv:2301.00001  \n  doi:10.1/test  \n")
        result = _read_id_file(str(f))
        assert result == ["arxiv:2301.00001", "doi:10.1/test"]

    def test_empty_file(self, tmp_path):
        f = tmp_path / "ids.txt"
        f.write_text("")
        result = _read_id_file(str(f))
        assert result == []


class TestPapersExportCLI:
    def test_export_bibtex_single(self, tmp_path):
        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)
            result = runner.invoke(cli, ["papers", "export", "--format", "bibtex"])
            assert result.exit_code == 0

    def test_export_bibtex_not_found(self, tmp_path):
        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)
            result = runner.invoke(cli, ["papers", "export", "--paper-id", "999"])
            assert result.exit_code != 0


class TestPapersTagCLI:
    def test_tag_and_untag(self, tmp_path):
        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)
            Path("data/pdfs").mkdir(parents=True)
            Path("data/texts").mkdir(parents=True)

            from psi_chat.graph.db import init_db
            db = init_db(Path("data/db/psi.db"))
            db.execute(
                "INSERT INTO papers (id, title, source) VALUES (1, 'Test Paper', 'local')"
            )
            db.commit()
            db.close()

            result = runner.invoke(cli, ["papers", "tag", "1", "quantum"])
            assert result.exit_code == 0
            assert "Tagged" in result.output

            result = runner.invoke(cli, ["papers", "show", "1"])
            assert "quantum" in result.output

            result = runner.invoke(cli, ["papers", "untag", "1", "quantum"])
            assert result.exit_code == 0
            assert "Removed" in result.output


class TestPapersUpdateCLI:
    def test_update_no_identifier(self, tmp_path):
        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)

            from psi_chat.graph.db import init_db
            db = init_db(Path("data/db/psi.db"))
            db.execute(
                "INSERT INTO papers (id, title, source) VALUES (1, 'Test', 'local')"
            )
            db.commit()
            db.close()

            result = runner.invoke(cli, ["papers", "update", "1"])
            assert result.exit_code != 0
            assert "no S2 ID" in result.output.lower() or "no s2 id" in result.output.lower() or result.exit_code != 0

    @patch("psi_chat.cli.asyncio.run")
    def test_update_with_s2_id(self, mock_run, tmp_path):
        mock_run.return_value = {
            "s2_id": "s2_new",
            "arxiv_id": "2301.00001",
            "doi": "10.1/test",
            "title": "Updated Title",
            "authors": ["Author A"],
            "abstract": "New abstract",
            "year": 2024,
        }

        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)

            from psi_chat.graph.db import init_db
            db = init_db(Path("data/db/psi.db"))
            db.execute(
                "INSERT INTO papers (id, title, s2_id, source) VALUES (1, 'Old Title', 's2_old', 'local')"
            )
            db.commit()
            db.close()

            result = runner.invoke(cli, ["papers", "update", "1"])
            assert result.exit_code == 0
            assert "Updated" in result.output


class TestSearchModeCLI:
    def test_keyword_mode_no_results(self, tmp_path):
        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)

            from psi_chat.graph.db import init_db
            init_db(Path("data/db/psi.db"))

            result = runner.invoke(cli, ["search", "nonexistent", "--mode", "keyword"])
            assert result.exit_code == 0
            assert "No results" in result.output


OLD_CITATIONS_DDL = """
CREATE TABLE citations (
    citing_paper_id INTEGER NOT NULL REFERENCES papers(id),
    cited_paper_id  INTEGER NOT NULL REFERENCES papers(id),
    PRIMARY KEY (citing_paper_id, cited_paper_id)
);
"""


@pytest.fixture
def old_db(tmp_path, monkeypatch):
    """A database from before the citation graph was removed."""
    from psi_chat import cli as cli_module
    from psi_chat.graph.db import init_db

    path = tmp_path / "db" / "psi.db"
    monkeypatch.setattr(cli_module, "SQLITE_PATH", path)
    monkeypatch.setattr(cli_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(cli_module, "CHROMA_PATH", str(tmp_path / "chroma"))
    db = init_db(path)
    db.executescript(OLD_CITATIONS_DDL)
    db.executemany(
        "INSERT INTO papers (id, title, source, pdf_path, ingested) VALUES (?, ?, ?, ?, ?)",
        [
            (1, "Real", "local", "pdfs/real.pdf", 1),
            (2, "Placeholder", "stub", None, 0),
            (3, "Tagged placeholder", "stub", None, 0),
            (4, "Placeholder with PDF", "stub", "pdfs/x.pdf", 0),
            (5, "Real, no PDF", "s2", None, 0),
        ],
    )
    db.execute("INSERT INTO tags VALUES (3, 'keep')")
    db.executemany("INSERT INTO citations VALUES (?, ?)", [(2, 1), (3, 1), (1, 4)])
    db.commit()
    yield db
    db.close()


def _paper_ids(db):
    return [r["id"] for r in db.execute("SELECT id FROM papers ORDER BY id")]


class TestCitationCleanupCLI:
    def test_reports_without_deleting(self, old_db):
        result = CliRunner().invoke(cli, ["papers", "cleanup-citations"])
        assert result.exit_code == 0
        assert "Placeholder papers: 1" in result.output
        assert "Nothing deleted" in result.output
        assert _paper_ids(old_db) == [1, 2, 3, 4, 5]
        assert old_db.execute("SELECT COUNT(*) FROM citations").fetchone()[0] == 3

    def test_yes_deletes_only_placeholders(self, old_db):
        result = CliRunner().invoke(cli, ["papers", "cleanup-citations", "--yes"])
        assert result.exit_code == 0, result.output
        assert _paper_ids(old_db) == [1, 3, 4, 5]

        result = CliRunner().invoke(cli, ["papers", "cleanup-citations", "--yes"])
        assert "Nothing to clean up" in result.output

    def test_remove_paper_with_old_citations(self, old_db):
        result = CliRunner().invoke(cli, ["papers", "remove", "1"])
        assert result.exit_code == 0, result.output
        assert _paper_ids(old_db) == [2, 3, 4, 5]


class TestImportLocalLookup:
    @pytest.mark.parametrize(
        ("lookup", "message"),
        [
            (AsyncMock(side_effect=RuntimeError("rate limited")), "lookup failed (rate limited)"),
            (AsyncMock(return_value=None), "No match found"),
        ],
    )
    def test_missing_metadata_is_reported(self, tmp_path, monkeypatch, lookup, message):
        from psi_chat import cli as cli_module

        monkeypatch.setattr(cli_module, "SQLITE_PATH", tmp_path / "db" / "psi.db")
        monkeypatch.setattr(cli_module, "DATA_DIR", tmp_path)
        monkeypatch.setattr(cli_module, "PDF_DIR", tmp_path / "pdfs")
        pdf = tmp_path / "paper.pdf"
        pdf.write_bytes(b"not a real pdf")
        crossref = AsyncMock(return_value=[])
        with (
            patch("psi_chat.downloader.crossref.search_crossref_by_title", crossref),
            patch("psi_chat.downloader.semantic_scholar.search_s2_by_title", lookup),
        ):
            result = CliRunner().invoke(cli, ["import-local", str(pdf), "--no-ingest"])
        assert result.exit_code == 0, result.output
        assert message in result.output


class TestSyncCLI:
    def _make_pdf(self, path):
        """Create a minimal valid PDF file."""
        path.write_bytes(
            b"%PDF-1.0\n1 0 obj<</Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R>>endobj\n"
            b"xref\n0 4\ntrailer<</Size 4/Root 1 0 R>>\nstartxref\n0\n%%EOF"
        )

    def test_copies_new_pdfs(self, tmp_path):
        source = tmp_path / "to_be_merged"
        source.mkdir()
        raw = tmp_path / "raw_pdf"
        raw.mkdir()

        self._make_pdf(source / "new_paper.pdf")
        self._make_pdf(raw / "existing.pdf")

        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)
            Path("data/pdfs").mkdir(parents=True)
            Path("data/texts").mkdir(parents=True)

            result = runner.invoke(
                cli, ["sync", str(source), "--raw-pdf", str(raw), "--no-ingest"]
            )
            assert result.exit_code == 0
            assert "Copied new_paper.pdf" in result.output
            assert (raw / "new_paper.pdf").exists()

    def test_skips_existing_pdfs(self, tmp_path):
        source = tmp_path / "to_be_merged"
        source.mkdir()
        raw = tmp_path / "raw_pdf"
        raw.mkdir()

        self._make_pdf(source / "same.pdf")
        self._make_pdf(raw / "same.pdf")

        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)

            result = runner.invoke(
                cli, ["sync", str(source), "--raw-pdf", str(raw), "--no-ingest"]
            )
            assert result.exit_code == 0
            assert "nothing to sync" in result.output.lower()

    def test_copies_companion_txt(self, tmp_path):
        source = tmp_path / "to_be_merged"
        source.mkdir()
        raw = tmp_path / "raw_pdf"
        raw.mkdir()

        self._make_pdf(source / "paper.pdf")
        (source / "paper.txt").write_text("Extracted text override")

        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)
            Path("data/pdfs").mkdir(parents=True)
            Path("data/texts").mkdir(parents=True)

            result = runner.invoke(
                cli, ["sync", str(source), "--raw-pdf", str(raw), "--no-ingest"]
            )
            assert result.exit_code == 0
            assert "Copied paper.txt" in result.output
            assert (raw / "paper.txt").exists()

    def test_empty_source(self, tmp_path):
        source = tmp_path / "empty"
        source.mkdir()

        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)

            result = runner.invoke(cli, ["sync", str(source)])
            assert result.exit_code == 0
            assert "No PDFs" in result.output
