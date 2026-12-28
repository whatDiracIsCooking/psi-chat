"""SQLite DDL for the papers, tags, passages and full-text tables."""

SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS papers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    s2_id           TEXT UNIQUE,
    arxiv_id        TEXT,
    doi             TEXT,
    title           TEXT NOT NULL,
    authors         TEXT,
    abstract        TEXT,
    year            INTEGER,
    pdf_path        TEXT,
    text_path       TEXT,
    source          TEXT,
    added_at        TEXT DEFAULT (datetime('now')),
    ingested        INTEGER DEFAULT 0,
    pdf_sha256      TEXT
);

CREATE INDEX IF NOT EXISTS idx_papers_arxiv_id ON papers(arxiv_id);
CREATE INDEX IF NOT EXISTS idx_papers_doi ON papers(doi);
CREATE INDEX IF NOT EXISTS idx_papers_s2_id ON papers(s2_id);

CREATE TABLE IF NOT EXISTS tags (
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    tag      TEXT NOT NULL,
    PRIMARY KEY (paper_id, tag)
);

CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(text);

CREATE TABLE IF NOT EXISTS chunks (
    id           INTEGER PRIMARY KEY,
    paper_id     INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    chunk_index  INTEGER NOT NULL,
    is_reference INTEGER NOT NULL DEFAULT 0,
    page         INTEGER,
    text         TEXT NOT NULL,
    UNIQUE (paper_id, chunk_index)
);

-- Indexes chunks.text without storing it again; the triggers keep the two in step.
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, content='chunks', content_rowid='id', tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS chunks_after_insert AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER IF NOT EXISTS chunks_after_delete AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
"""
