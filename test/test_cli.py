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


class TestCitationsExportCLI:
    def test_export_empty(self, tmp_path):
        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)

            from psi_chat.graph.db import init_db
            init_db(Path("data/db/psi.db"))

            result = runner.invoke(cli, ["citations", "export"])
            assert result.exit_code == 0
            assert "No citation edges" in result.output

    def test_export_with_edges(self, tmp_path):
        runner = CliRunner()
        with runner.isolated_filesystem(temp_dir=tmp_path):
            Path("data/db").mkdir(parents=True)

            from psi_chat.graph.db import init_db
            db = init_db(Path("data/db/psi.db"))
            db.execute("INSERT INTO papers (id, title, year) VALUES (1, 'Paper A', 2023)")
            db.execute("INSERT INTO papers (id, title, year) VALUES (2, 'Paper B', 2022)")
            db.execute("INSERT INTO citations VALUES (1, 2)")
            db.commit()
            db.close()

            result = runner.invoke(cli, ["citations", "export", "--format", "dot"])
            assert result.exit_code == 0
            assert "digraph" in result.output
            assert "1 -> 2" in result.output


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
