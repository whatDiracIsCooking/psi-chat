"""Shared pytest fixtures: in-memory SQLite database and temp data directory."""

import sqlite3
from pathlib import Path

import pytest

from psi_chat.graph.db import init_db


@pytest.fixture
def db():
    conn = init_db(Path(":memory:"))
    yield conn
    conn.close()


@pytest.fixture
def tmp_data_dir(tmp_path):
    for sub in ("pdfs", "texts", "db"):
        (tmp_path / sub).mkdir()
    return tmp_path
