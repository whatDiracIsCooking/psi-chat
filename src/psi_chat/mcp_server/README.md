# mcp_server

FastMCP server exposing the paper library to Claude via the Model Context Protocol.

## Modules

| File | Description |
|------|-------------|
| `server.py` | `create_app()` factory returning a FastMCP instance with 7 registered tools. |

## Tools

| Tool | Description |
|------|-------------|
| `search_papers` | Hybrid (semantic + keyword) passage search across all papers |
| `search_paper` | The same, within a specific paper |
| `keyword_search` | Full-text keyword search (FTS5) |
| `list_papers` | Browse library with optional year filter |
| `get_paper_details` | Full metadata including abstract |
| `get_paper_text` | Full extracted text of a paper |
| `get_related_papers` | Find similar papers via embeddings |

`search_papers` and `search_paper` use `psi_chat.search.hybrid_search()`, which leaves out
reference lists and reranks the best passages with `PSI_RERANKER_MODEL`. `page` is the PDF page,
counted from 1, or null. `score` only ranks results within one search; `matched_by` lists which of
`semantic` and `keyword` found the passage.

At startup, `create_app()` indexes the passages of papers ingested before hybrid search existed.

## Transport

- **stdio**: For Claude Desktop / local CLI usage
- **streamable-http**: For Docker, serves on port 8321 at `/mcp`
