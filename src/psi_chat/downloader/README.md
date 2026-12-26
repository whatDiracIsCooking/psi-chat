# downloader

Async backends for fetching paper metadata and PDFs from external APIs.

## Modules

| File | Description |
|------|-------------|
| `arxiv.py` | arXiv Atom API for metadata + direct PDF download. 3s rate limit between requests. |
| `semantic_scholar.py` | Semantic Scholar Graph API for metadata, citation data, and title-based paper search. Exponential backoff on 429s. |
| `unpaywall.py` | Unpaywall API for open-access PDF lookup by DOI. |
| `resolve.py` | Unified entry point: parses identifier prefixes (`arxiv:`, `doi:`, `s2:`), validates format, resolves metadata via S2 with arXiv fallback, downloads PDF via arXiv > Unpaywall > skip. |
| `http_utils.py` | Streaming download helper with configurable size limit. |

## Identifier formats

- `arxiv:2301.00774` or bare `2301.00774`
- `doi:10.1234/example`
- `s2:abc123def` (Semantic Scholar corpus ID)
- Bare DOIs starting with `10.` are auto-detected

## Rate limiting

- **arXiv**: 3-second delay between requests (API policy)
- **Semantic Scholar**: `asyncio.Semaphore` — 1 concurrent request without API key, 10 with key. Retries on 429 with exponential backoff (2s, 4s, 8s).
- **Unpaywall**: No explicit rate limit; requires email parameter.
