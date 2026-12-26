"""SQLite connection factory with WAL mode and schema initialization."""

import sqlite3
from pathlib import Path

from .schema import SCHEMA_DDL


def get_connection(db_path: Path) -> sqlite3.Connection:
    """Open a SQLite connection with WAL journal mode and foreign keys enabled."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Path) -> sqlite3.Connection:
    """Open a connection and create tables if they don't exist."""
    conn = get_connection(db_path)
    conn.executescript(SCHEMA_DDL)
    return conn


def has_citations_table(conn: sqlite3.Connection) -> bool:
    """Whether this database still has the table used by the removed citation graph."""
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'citations'"
    ).fetchone() is not None
