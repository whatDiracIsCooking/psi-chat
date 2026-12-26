"""Tests for SQLite schema creation and basic CRUD operations."""

from pathlib import Path

from psi_chat.graph.db import init_db


def test_schema_creates_tables():
    conn = init_db(Path(":memory:"))
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    ]
    assert "papers" in tables
    assert "citations" in tables
    conn.close()


def test_insert_and_query_paper():
    conn = init_db(Path(":memory:"))
    conn.execute(
        "INSERT INTO papers (title, arxiv_id, source) VALUES (?, ?, ?)",
        ("Test Paper", "2301.00001", "arxiv"),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM papers WHERE arxiv_id = ?", ("2301.00001",)).fetchone()
    assert row["title"] == "Test Paper"
    assert row["ingested"] == 0
    conn.close()


def test_citation_foreign_keys():
    conn = init_db(Path(":memory:"))
    conn.execute("INSERT INTO papers (id, title) VALUES (1, 'Paper A')")
    conn.execute("INSERT INTO papers (id, title) VALUES (2, 'Paper B')")
    conn.execute("INSERT INTO citations (citing_paper_id, cited_paper_id) VALUES (1, 2)")
    conn.commit()
    rows = conn.execute(
        "SELECT * FROM citations WHERE citing_paper_id = 1"
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["cited_paper_id"] == 2
    conn.close()
