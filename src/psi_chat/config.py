"""Centralized configuration from environment variables."""

from pathlib import Path
import os

DATA_DIR = Path(os.environ.get("PSI_DATA_DIR", "./data"))
PDF_DIR = DATA_DIR / "pdfs"
TEXT_DIR = DATA_DIR / "texts"
DB_DIR = DATA_DIR / "db"
SQLITE_PATH = DB_DIR / "psi.db"
CHROMA_PATH = str(DB_DIR / "chroma")

S2_API_KEY = os.environ.get("S2_API_KEY", "")
UNPAYWALL_EMAIL = os.environ.get("UNPAYWALL_EMAIL", "")
EMBEDDING_MODEL = os.environ.get("PSI_EMBEDDING_MODEL", "all-MiniLM-L6-v2")
# Empty turns reranking off.
RERANKER_MODEL = os.environ.get("PSI_RERANKER_MODEL", "cross-encoder/ms-marco-MiniLM-L6-v2")

MCP_PORT = int(os.environ.get("PSI_MCP_PORT", "8321"))
MCP_TOKEN = os.environ.get("PSI_MCP_TOKEN", "")
MAX_PDF_BYTES = int(os.environ.get("PSI_MAX_PDF_MB", "100")) * 1_000_000


def safe_filename(name: str) -> str:
    """Sanitize a filename to prevent path traversal."""
    name = Path(name).name
    name = name.lstrip(".")
    if not name:
        raise ValueError(f"Invalid filename: {name!r}")
    return name
