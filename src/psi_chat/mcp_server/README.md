# mcp_server

FastMCP server exposing the paper library to Claude via the Model Context Protocol.

## Modules

| File | Description |
|------|-------------|
| `server.py` | `create_app()` factory returning a FastMCP instance with 9 registered tools. |

## Tools

| Tool | Description |
|------|-------------|
| `search_papers` | RAG search across all papers |
| `search_paper` | Search within a specific paper |
| `list_papers` | Browse library with optional year filter |
| `get_paper_details` | Full metadata including abstract |
| `get_paper_text` | Full extracted text of a paper |
| `get_paper_citations` | Papers that cite this paper |
| `get_paper_references` | Papers this paper cites |
| `get_citation_network` | Citation subgraph around a paper |
| `find_common_references` | Shared references between two papers |

## Transport

- **stdio**: For Claude Desktop / local CLI usage
- **streamable-http**: For Docker, serves on port 8321 at `/mcp`
