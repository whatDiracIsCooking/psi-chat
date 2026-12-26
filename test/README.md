# test

Test suite for psi-chat. Uses pytest with pytest-asyncio for async test and respx for HTTP mocking.

## Test files

| File | Description |
|------|-------------|
| `conftest.py` | Shared fixtures: in-memory SQLite `db`, `tmp_data_dir` with `pdfs/texts/db` subdirs. |
| `test_schema.py` | SQLite schema creation, paper insert/query, citation foreign keys. |
| `test_config.py` | Configuration constants and `safe_filename()`. |
| `test_downloader.py` | arXiv, Semantic Scholar (including title search), and Unpaywall backends with mocked HTTP via respx. Identifier validation and download size limits. |
| `test_ingest.py` | PDF text extraction (pymupdf fixture), OCR fallback, user-supplied `.txt` override, chunking strategies, edge cases. |
| `test_graph.py` | Citation graph queries, tags, FTS5 full-text search, citation edge export. |
| `test_export.py` | BibTeX formatting and DOT graph output. |
| `test_cli.py` | CLI commands: batch add file parsing, tag/untag, papers update, keyword search, citations export, sync. |

## Running

```bash
pytest test/             # all test
pytest test/ -v          # verbose
pytest test/ -k chunk    # filter by name
```
