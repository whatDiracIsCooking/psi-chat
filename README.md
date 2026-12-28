# psi-chat

Download, manage, and chat with scientific papers. Dockerized CLI + MCP server for RAG search over a local paper library.

## Quick start

```bash
docker compose build
docker compose up -d          # start MCP server on :8321

# add papers
docker compose run --rm psi add arxiv:2301.00774
docker compose run --rm psi import-local /raw_pdf   # bulk import local PDFs

# search
docker compose run --rm psi search "Gaussian integrals"

# list library
docker compose run --rm psi papers list
```

## Architecture

```
raw_pdf/           local PDFs to import
data/              persistent volume (SQLite, ChromaDB, PDFs, extracted text)
src/psi_chat/
  downloader/      arXiv, Crossref, Semantic Scholar, Unpaywall backends
  graph/           SQLite schema + paper queries
  ingest/          PDF→text (pymupdf + Tesseract OCR fallback), chunking, embedding (sentence-transformers)
  mcp_server/      FastMCP server exposing 7 tools for Claude
  search.py        hybrid search: semantic + keyword rankings, without reference lists
  rerank.py        reorders the best passages with a cross-encoder
  benchmark.py     search quality measurements
  export.py        BibTeX export
  naming.py        author-year citation keys and PDF file names
  cli.py           click CLI
```

## CLI reference

```
psi add <identifier>                   # download + ingest (metadata: arXiv/Crossref/S2; PDF: arXiv/Unpaywall)
    identifiers: arxiv:ID, doi:DOI, s2:ID, or bare arXiv ID / DOI
    --no-ingest                        # skip auto-ingest
    --from-file <path>                 # add multiple papers from a file (one ID per line)

psi import-local <path>               # import a local PDF or directory of PDFs
    --no-ingest                        # skip auto-ingest
    --no-link                          # skip the metadata lookup, e.g. when offline
                                       # (run 'psi papers link-all' afterwards)
    titles come from PDF metadata, else the largest-font text on page 1
    looks up authors, year etc. by the arXiv ID or DOI printed in the PDF, else by title:
        arXiv and Crossref first, Semantic Scholar only if they find nothing;
        a match is used only if its title (and, for title searches, an author) is in the PDF
    skips PDFs already in the library (same contents, or same arXiv ID / DOI), whatever
        their file name; supplements are imported but not auto-linked
    .txt companion files override PDF text extraction

psi convert <pdf>...                  # PDF -> .txt with LaTeX equations, via MinerU
    --tier basic|standard|advanced     # MinerU quality tier (default: standard)
    --force                            # overwrite an existing .txt

psi sync <source_dir>                 # copy new PDFs from source into raw_pdf + import
    --raw-pdf DIR                      # target directory (default: raw_pdf)
    --no-ingest                        # skip auto-ingest
    also copies companion .txt files

psi papers list [--year YEAR]          # list papers
    --tag TAG                          # filter by tag
psi papers show <id>                   # detailed metadata (includes tags)
psi papers remove <id>                 # delete paper + embeddings
psi papers link <id> <identifier>      # set metadata by arxiv:ID, doi:DOI, or s2:ID
psi papers link-all                    # look up papers that have no authors yet
psi papers export [--format bibtex]    # export library as BibTeX
    --paper-id ID                      # export a single paper
psi papers tag <id> <tag>              # add a tag
psi papers untag <id> <tag>            # remove a tag
psi papers update <id>                 # re-fetch metadata by DOI, arXiv ID or S2 ID
psi papers rename [<id>]               # preview standard names for the library's PDFs, e.g.
                                       # almlof1982-principles-for-a-direct-scf-approach.pdf
    --yes                              # rename them (raw_pdf/ is never touched)
psi papers cleanup-citations           # report leftovers of the removed citation graph
    --yes                              # delete them
psi papers related <id> [--top-k N]    # find similar papers via embedding similarity

psi search <query> [--top-k N]        # RAG search across all papers
    --paper-id ID                      # restrict to one paper (not with --mode keyword)
    --mode hybrid|semantic|keyword     # search mode (default: hybrid)
        hybrid merges the semantic and keyword rankings, leaves out reference lists and
        reranks the best 50 passages;
        keyword lists matching papers instead of passages

psi benchmark <questions.json>         # compare search methods on questions
                                       # with known answers (see benchmark/README.md)

psi ingest paper <id>                  # ingest a specific paper
    --force                            # re-extract and re-embed even if already ingested
    --text-file FILE                   # replace the paper's text with this file
    --mineru                           # replace it with a MinerU conversion of the PDF
    --tier basic|standard|advanced     # MinerU quality tier, with --mineru
psi ingest all                         # ingest all pending
psi ingest pages                       # add page numbers to papers ingested without them

psi serve [--transport stdio|streamable-http] [--port 8321]
```

## Better equations with MinerU

The built-in extractor loses most displayed equations, and scanned books come out worst.
[MinerU](https://github.com/opendatalab/MinerU) reads them as LaTeX and keeps tables. It
has its own image, so the server's stays small. It needs an NVIDIA GPU and the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

```bash
docker compose build convert            # once; a 12 GB image
docker compose run --rm convert 104     # convert paper 104 and replace its text
```

The first run downloads 2.6 GB of models into the `mineru-models` volume. On a 10 GB
RTX 3080 a 74-page paper took 2 to 6 minutes and a 479-page scanned book took 13. The book
used up to 9.6 GB of GPU memory, so run one conversion at a time and close other programs
that use the GPU.

Equations can still be wrong while looking right, so check one against the PDF before
relying on it. Figures, and tables MinerU reads as pictures, become `[image]`.
`docker compose run --rm psi ingest paper ID --force` goes back to the built-in extractor.

Without Docker, or for a PDF that is not in the library yet, install MinerU on the host
(`uv tool install "mineru==4.5.6"`) and run `psi convert raw_pdf/book.pdf`. It writes
`raw_pdf/book.txt`, which `psi import-local` picks up. For a paper already in the library,
pass the file to `psi ingest paper ID --text-file`.

## MCP tools

The server exposes 7 tools for Claude:

| Tool | Description |
|------|-------------|
| `search_papers` | hybrid (semantic + keyword) passage search across all papers |
| `search_paper` | the same, within a specific paper |
| `keyword_search` | full-text keyword search (FTS5) |
| `list_papers` | browse library (filter by year, tag) |
| `get_paper_details` | full metadata + abstract + tags |
| `get_paper_text` | full extracted text |
| `get_related_papers` | find similar papers via embeddings |

Passages come with the `page` they are on, counted from the start of the PDF, so it can differ
from the printed number. It is empty where the page is unclear.

Connect via `.mcp.json` (already configured for `http://localhost:8321/mcp`).

If `PSI_MCP_TOKEN` is set, HTTP clients must send it. Export the variable in the shell
that starts Claude Code and add this to the `psi` entry in `.mcp.json`:

```json
"headers": { "Authorization": "Bearer ${PSI_MCP_TOKEN}" }
```

### From a devcontainer

Inside another container, `localhost` is that container. `compose.yml` therefore also
publishes the server on `172.17.0.1`, the default Docker bridge gateway on Linux, which
works from both the host and containers. Register it for all projects, on the host and in
any container that has its own `~/.claude.json`:

```bash
claude mcp add --scope user --transport http psi http://172.17.0.1:8321/mcp
```

Any container on the machine can then read the library unless `PSI_MCP_TOKEN` is set.

If `docker compose up` cannot bind `172.17.0.1` (Docker Desktop, or a custom bridge
address), change or remove that line in `compose.yml`. On Docker Desktop, containers can
use `http://host.docker.internal:8321/mcp` instead.

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `PSI_DATA_DIR` | `/data` (Docker) / `./data` (local) | data directory |
| `S2_API_KEY` | | Semantic Scholar API key (optional; it is only the fallback for metadata) |
| `UNPAYWALL_EMAIL` | | email for Unpaywall API (required for OA PDF lookup) |
| `PSI_EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | sentence-transformers model |
| `PSI_RERANKER_MODEL` | `cross-encoder/ms-marco-MiniLM-L6-v2` | cross-encoder that reorders search results; set it to nothing to turn it off |
| `PSI_MCP_PORT` | `8321` | MCP server port |
| `PSI_MCP_TOKEN` | | bearer token for MCP server auth (optional) |
| `PSI_MINERU_BIN` | `mineru-kit` | MinerU program used by `psi convert` |
| `PSI_MAX_PDF_MB` | `100` | max PDF download size in MB |

## Setup

```bash
cp .env.example .env   # edit with your API keys
```

## Upgrading from a version without hybrid search or page numbers

Rebuild and restart. The server then builds the passage index from the stored passages, which
takes seconds and re-embeds nothing. `ingest pages` then finds the page of each passage by
matching it with the PDFs. It takes a few minutes if there are scanned books.

```bash
docker compose build
docker compose up -d
docker compose run --rm psi ingest pages
docker compose build convert   # only if you use MinerU
```

Scanned PDFs ingested before this version were read at too low a resolution, which left much
of their text unreadable. Run `psi ingest paper ID --force` to read one again, unless its text
comes from MinerU.

Do not skip the last step if you use `convert`: an old image does not update the new index, so
keyword matches for papers it converts would come from their old text.

## Upgrading from a version with the citation graph

The citation graph has been removed. Existing databases keep working, but may still hold
placeholder papers it created. Preview them, then delete them:

```bash
docker compose build
docker compose run --rm psi papers cleanup-citations
docker compose run --rm psi papers cleanup-citations --yes
docker compose up -d
```

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest test/
```
# psi-chat
