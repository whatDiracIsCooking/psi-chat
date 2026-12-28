# graph

SQLite-backed paper metadata store.

## Modules

| File | Description |
|------|-------------|
| `schema.py` | DDL for `papers`, `tags`, `chunks` and full-text tables, with indexes on `arxiv_id`, `doi`, `s2_id`, `pdf_sha256`. |
| `db.py` | Connection factory with WAL mode and `check_same_thread=False` for MCP threading. `init_db()` adds columns missing from older databases. |
| `queries.py` | Queries: lookup, list, tags, full-text search, and cleanup of old citation data. |
| `chunks.py` | The passage index: storing a paper's passages and ranking them by BM25. |

## Schema

- **papers**: `id` (auto-increment PK), `s2_id` (UNIQUE, nullable), `arxiv_id`, `doi`, `title`, `authors` (JSON array), `abstract`, `year`, `pdf_path`, `text_path`, `source`, `added_at`, `ingested` flag, `pdf_sha256` (used to detect duplicate imports; filled in for older papers by the next `import-local`).
- **tags**: `(paper_id, tag)` composite PK, `paper_id` FK to `papers.id`.
- **chunks**: one row per passage, with the same `(paper_id, chunk_index)` as in ChromaDB and an `is_reference` flag for reference lists and the PDF `page` (null if unknown). Triggers keep `chunks_fts` in step.
- **papers_fts**, **chunks_fts**: FTS5 indexes of whole papers (for `keyword_search`) and of passages (for hybrid search).

## Notes

- `s2_id` is nullable (SQL NULL) so papers without Semantic Scholar data don't violate the UNIQUE constraint.
- `authors` is stored as a JSON-encoded list of strings and parsed back to a list by `_row_to_dict()`.
- WAL journal mode allows concurrent readers during MCP server operation.
