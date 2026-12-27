# mcp_server

FastMCP server exposing the paper library to Claude via the Model Context Protocol.

## Modules

| File | Description |
|------|-------------|
| `server.py` | `create_app()` factory returning a FastMCP instance with 7 registered tools. |

## Tools

| Tool | Description |
|------|-------------|
| `search_papers` | RAG search across all papers |
| `search_paper` | Search within a specific paper |
| `keyword_search` | Full-text keyword search (FTS5) |
| `list_papers` | Browse library with optional year filter |
| `get_paper_details` | Full metadata including abstract |
| `get_paper_text` | Full extracted text of a paper |
| `get_related_papers` | Find similar papers via embeddings |

## Transport

- **stdio**: For Claude Desktop / local CLI usage
- **streamable-http**: For Docker, serves on port 8321 at `/mcp`
