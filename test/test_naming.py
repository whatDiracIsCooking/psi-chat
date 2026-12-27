"""Tests for citation keys, standard PDF names, and the rename command."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from psi_chat import cli as cli_module
from psi_chat.cli import cli
from psi_chat.graph.db import init_db
from psi_chat.naming import cite_key, library_stem


def paper(title="A Direct Approach", author="Jan Almlöf", year=1982):
    return {"title": title, "authors": [author] if author else None, "year": year}


@pytest.mark.parametrize(
    ("author", "key"),
    [("Jan Almlöf", "almlof1982"), ("Chr. Møller", "moller1982"), (None, "unknown1982")],
)
def test_cite_key(author, key):
    assert cite_key(paper(author=author)) == key


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        ("LICAO–MO ab‐initio: Schrödinger’s\x01Way", "licao-mo-ab-initio-schrodingers-way"),
        ("Density ﬁtting", "density-fitting"),
        ("word " * 30, "-".join(["word"] * 12)),
        ("Defects in Si", "defects-in"),
        ("../../etc/passwd", "etc-passwd"),
    ],
)
def test_title_slug(title, slug):
    assert library_stem(paper(title), "x") == f"almlof1982-{slug}"


def test_library_stem_is_stable_and_marks_supplements():
    base = "almlof1982-a-direct-approach"
    assert library_stem(paper(), "ct1_si_001") == f"{base}-si"
    for name in (base, f"{base}-2", f"{base}-si", f"{base}-si-2"):
        assert library_stem(paper(), name) == name


@pytest.mark.parametrize("p", [paper(author=None), paper(year=None), paper(title="β")])
def test_library_stem_needs_metadata(p):
    assert library_stem(p, "x") is None


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(cli_module, "PDF_DIR", tmp_path / "pdfs")
    monkeypatch.setattr(cli_module, "SQLITE_PATH", tmp_path / "db" / "psi.db")
    (tmp_path / "pdfs").mkdir()
    db = init_db(tmp_path / "db" / "psi.db")

    def add(name, create=True, **kw):
        p = paper(**kw)
        if create:
            (tmp_path / "pdfs" / name).write_text(name)
        db.execute(
            "INSERT INTO papers (title, authors, year, pdf_path) VALUES (?, ?, ?, ?)",
            (p["title"], json.dumps(p["authors"]), p["year"], f"pdfs/{name}"),
        )
        db.commit()

    db_paths = lambda: [r[0] for r in db.execute("SELECT pdf_path FROM papers ORDER BY id")]
    yield tmp_path, add, db_paths
    db.close()


def rename(*args):
    return CliRunner().invoke(cli, ["papers", "rename", *args])


def test_preview_changes_nothing(lib):
    root, add, paths = lib
    add("a.pdf")
    result = rename()
    assert "almlof1982-a-direct-approach.pdf" in result.output
    assert "Nothing changed" in result.output
    assert paths() == ["pdfs/a.pdf"]
    assert (root / "pdfs/a.pdf").exists()


def test_rename_moves_files_and_paths_and_is_repeatable(lib):
    root, add, paths = lib
    for name in (" a.pdf", "b.pdf", "c.pdf"):
        add(name)
    add("unlinked.pdf", author=None, year=None)
    add("gone.pdf", create=False)
    # An unrelated file already has the name the first paper would get.
    (root / "pdfs/almlof1982-a-direct-approach.pdf").write_text("other")

    result = rename("--yes")
    assert result.exit_code == 0, result.output
    base = "pdfs/almlof1982-a-direct-approach"
    assert paths() == [
        f"{base}-2.pdf", f"{base}-3.pdf", f"{base}-4.pdf", "pdfs/unlinked.pdf", "pdfs/gone.pdf"
    ]
    contents = [(root / p).read_text() for p in paths()[:4]]
    assert contents == [" a.pdf", "b.pdf", "c.pdf", "unlinked.pdf"]
    assert (root / f"{base}.pdf").read_text() == "other"
    assert "file is missing" in result.output
    assert "Nothing to rename" in rename("--yes").output


def test_rename_one_paper(lib):
    _, add, paths = lib
    add("a.pdf")
    add("b.pdf", title="Second Paper")
    rename("2", "--yes")
    assert paths() == ["pdfs/a.pdf", "pdfs/almlof1982-second-paper.pdf"]
    assert rename("99").exit_code == 1


def test_shared_file_is_left_alone(lib):
    _, add, paths = lib
    add("a.pdf")
    add("a.pdf")
    assert "shared by several papers" in rename("--yes").output
    assert paths() == ["pdfs/a.pdf"] * 2


def test_failed_move_leaves_database_unchanged(lib, monkeypatch):
    root, add, paths = lib
    add("a.pdf")

    def fail(self, target):
        raise PermissionError("read-only")

    monkeypatch.setattr(Path, "rename", fail)
    assert isinstance(rename("--yes").exception, PermissionError)
    assert paths() == ["pdfs/a.pdf"]
    assert (root / "pdfs/a.pdf").exists()
