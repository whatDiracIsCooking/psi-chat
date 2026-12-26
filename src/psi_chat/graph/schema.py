"""SQLite DDL for papers and citations tables."""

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
    ingested        INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_papers_arxiv_id ON papers(arxiv_id);
CREATE INDEX IF NOT EXISTS idx_papers_doi ON papers(doi);
CREATE INDEX IF NOT EXISTS idx_papers_s2_id ON papers(s2_id);

CREATE TABLE IF NOT EXISTS citations (
    citing_paper_id INTEGER NOT NULL REFERENCES papers(id),
    cited_paper_id  INTEGER NOT NULL REFERENCES papers(id),
    PRIMARY KEY (citing_paper_id, cited_paper_id)
);

CREATE INDEX IF NOT EXISTS idx_citations_citing ON citations(citing_paper_id);
CREATE INDEX IF NOT EXISTS idx_citations_cited ON citations(cited_paper_id);

CREATE TABLE IF NOT EXISTS tags (
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    tag      TEXT NOT NULL,
    PRIMARY KEY (paper_id, tag)
);

CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(text);
"""
