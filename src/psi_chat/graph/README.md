# graph

SQLite-backed paper metadata store and citation graph.

## Modules

| File | Description |
|------|-------------|
| `schema.py` | DDL for `papers` and `citations` tables, with indexes on `arxiv_id`, `doi`, `s2_id`. |
| `db.py` | Connection factory with WAL mode and `check_same_thread=False` for MCP threading. |
| `queries.py` | Read queries: lookup, search, list, citation/reference traversal, graph expansion, common references. |
| `citations.py` | Citation hydration via Semantic Scholar: BFS traversal, stub upsert for discovered papers, edge insertion. |

## Schema

- **papers**: `id` (auto-increment PK), `s2_id` (UNIQUE, nullable), `arxiv_id`, `doi`, `title`, `authors` (JSON array), `abstract`, `year`, `pdf_path`, `text_path`, `source`, `added_at`, `ingested` flag.
- **citations**: `(citing_paper_id, cited_paper_id)` composite PK, both FK to `papers.id`.

## Notes

- `s2_id` is nullable (SQL NULL) so papers without Semantic Scholar data don't violate the UNIQUE constraint.
- `authors` is stored as a JSON-encoded list of strings and parsed back to a list by `_row_to_dict()`.
- WAL journal mode allows concurrent readers during MCP server operation.
