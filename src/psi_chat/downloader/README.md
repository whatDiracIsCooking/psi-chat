# downloader

Async backends for fetching paper metadata and PDFs from external APIs.

## Modules

| File | Description |
|------|-------------|
| `arxiv.py` | arXiv Atom API for metadata + direct PDF download. 3s rate limit between requests. |
| `crossref.py` | Crossref REST API for metadata by DOI and title search. No key needed. |
| `semantic_scholar.py` | Semantic Scholar Graph API for metadata and title search. |
| `metadata.py` | Metadata by identifier: arXiv or Crossref, with Semantic Scholar as the fallback. |
| `unpaywall.py` | Unpaywall API for open-access PDF lookup by DOI. |
| `resolve.py` | Unified entry point: parses identifier prefixes (`arxiv:`, `doi:`, `s2:`), validates format, resolves metadata through `metadata.py`, downloads PDF via arXiv > Unpaywall > arXiv version known to S2 > skip. |
| `http_utils.py` | Rate limiter, retries with backoff, and a size-limited streaming download. |

## Identifier formats

- `arxiv:2301.00774` or bare `2301.00774`
- `doi:10.1234/example`
- `s2:abc123def` (Semantic Scholar corpus ID)
- Bare DOIs starting with `10.` are auto-detected

## Rate limiting

- **arXiv**: 3-second delay between requests (API policy)
- **Crossref** and **Semantic Scholar**: 1 request per second each, which is also the limit of a new S2 API key. Keyless S2 users share one limit and often get 429.
- arXiv metadata, Crossref and S2 requests retry on 429 and 503 with exponential backoff (2s, 4s, 8s, 16s).
- **Unpaywall**: No explicit rate limit; requires email parameter.
