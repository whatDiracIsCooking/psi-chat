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
    _add_missing_columns(conn)
    return conn


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    """Bring a database created by an older version up to the current schema."""
    for table, column, kind in (("papers", "pdf_sha256", "TEXT"), ("chunks", "page", "INTEGER")):
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column in columns:
            continue
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        except sqlite3.OperationalError as e:
            # The server and the CLI may both upgrade the same database at once.
            if "duplicate column" not in str(e):
                raise
    conn.execute("CREATE INDEX IF NOT EXISTS idx_papers_pdf_sha256 ON papers(pdf_sha256)")
    conn.commit()


def has_citations_table(conn: sqlite3.Connection) -> bool:
    """Whether this database still has the table used by the removed citation graph."""
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'citations'"
    ).fetchone() is not None
