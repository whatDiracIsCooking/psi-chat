# test

Test suite for psi-chat. Uses pytest with pytest-asyncio for async test and respx for HTTP mocking.

## Test files

| File | Description |
|------|-------------|
| `conftest.py` | Shared fixtures: in-memory SQLite `db`, `tmp_data_dir` with `pdfs/texts/db` subdirs. |
| `test_schema.py` | SQLite schema creation and upgrade, paper insert/query. |
| `test_config.py` | Configuration constants and `safe_filename()`. |
| `test_downloader.py` | arXiv, Crossref, Semantic Scholar and Unpaywall backends, the metadata fallback order, and rate limiting, with mocked HTTP via respx. Identifier validation and download size limits. |
| `test_ingest.py` | PDF text extraction (pymupdf fixture), OCR fallback, user-supplied `.txt` override, chunking strategies, edge cases. |
| `test_mineru.py` | MinerU output cleanup, `psi convert` with a stand-in program, and `psi ingest paper` with `--text-file` and `--mineru`. |
| `test_identify.py` | arXiv ID and DOI detection, title matching, supplements, and how import, `add` and `link-all` use them (duplicates, wrong identifiers). |
| `test_graph.py` | Paper queries, tags, FTS5 full-text search. |
| `test_search.py` | Reference-list detection, the passage index and its backfill, hybrid ranking and reranking (models mocked), and benchmark scoring. |
| `test_pages.py` | Matching passages to PDF pages, `psi ingest pages`, and OCR of garbled pages. |
| `test_naming.py` | Citation keys, standard PDF names, and `papers rename`. |
| `test_export.py` | BibTeX formatting. |
| `test_cli.py` | CLI commands: batch add file parsing, tag/untag, papers update, keyword search, citation cleanup, sync. |

## Running

```bash
pytest test/             # all test
pytest test/ -v          # verbose
pytest test/ -k chunk    # filter by name
```
