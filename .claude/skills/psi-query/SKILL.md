---
name: psi-query
description: Query the psi-chat paper library through the psi MCP server — hybrid RAG search, FTS5 keyword search, and browsing papers. Use whenever the user asks what the library says about a topic, to find or compare papers, to pull passages from an ingested paper, or to answer a research question from their own PDFs rather than the open web.
---

# Querying the psi paper library

The `psi` MCP server (`http://localhost:8321/mcp`, defined in `.mcp.json`) is the read
interface to the local paper library. All 7 `mcp__psi__*` tools are **read-only** —
nothing here adds, ingests, or links. Those are CLI operations
(`docker compose run --rm psi ...`); see the CLI reference in `README.md`.

If every tool call errors, the server is probably down: `docker compose up -d`.

## Check the library's shape before trusting an empty result

Several tools return `[]` for reasons that have nothing to do with the query. One
command distinguishes "no match" from "that data was never populated":

```bash
docker compose exec -T psi python -c "
import sqlite3
from psi_chat.config import SQLITE_PATH
c = sqlite3.connect(SQLITE_PATH)
q = lambda s: c.execute(s).fetchone()[0]
print('papers       ', q('select count(*) from papers'))
print('ingested     ', q('select count(*) from papers where ingested=1'))
print('with authors ', q(\"select count(*) from papers where coalesce(authors, '') not in ('', '[]')\"))
print('with year    ', q('select count(*) from papers where year is not null'))
print('tag rows     ', q('select count(*) from tags'))
"
```

Run it once at the start of a session that leans on metadata, year filters, or tags.
Interpreting the counts:

- **`with authors` is 0** → no metadata was ever looked up. `authors`, `year` and
  `abstract` are `null` for every paper; only `title`, the extracted text and any arXiv ID
  or DOI printed in the PDF exist. `psi papers link-all` fills them in.
- **A missing `abstract`** is not a fact about the paper: Crossref often has none.
  A missing `s2_id` is normal too, since Semantic Scholar is only the fallback.
- **`with year` / `tag rows` is 0** → the `year=` and `tag=` filters on `list_papers`
  match nothing. Call it unfiltered and filter by title yourself.

When the counts are non-zero, the corresponding tools work normally and these caveats
drop away.

## Choosing a search tool

| Want | Use |
|---|---|
| Concepts, paraphrase, "what does the library say about X" | `search_papers` |
| Passages inside one known paper | `search_paper` with its `paper_id` |
| Every paper that mentions an exact term, an author or a cited work | `keyword_search` |
| Papers similar to one you already found | `get_related_papers` |
| Just browsing what's there | `list_papers` |

`search_papers` and `search_paper` already merge semantic and keyword rankings, so one
question with the method's name in it is enough. `matched_by` says which ranking found a
passage. `keyword_search` ranks whole papers rather than passages: use it to list the papers
that mention something.

`paper_id` is an integer that only comes from a prior `list_papers`, `search_papers`, or
`keyword_search` result. There is no lookup-by-title tool; to resolve a title, search for
it and read the `id` off the hit.

## FTS5 syntax in `keyword_search`

The query string is run as FTS5 syntax. If FTS5 rejects it (as with `Hartree-Fock`), the
server retries with the terms quoted, so punctuation no longer raises an error.

**Quote any multi-word or punctuated phrase.** This is also the more accurate search:
PDF extraction preserves whatever dash the typesetter used, so the same term appears as
`Hartree-Fock`, `Hartree–Fock`, and `Hartree−Fock` across the library. FTS5 tokenizes on
non-alphanumerics, so the quoted phrase matches all three variants at once — while
unquoted words (`Hartree Fock`) match papers containing both words anywhere.

Unquoted queries are still useful for boolean work: bare terms are `AND`-ed, and `OR`,
`NOT`, and `term*` prefix matching are available. Reserve them for single alphanumeric
tokens.

Results carry a `snippet` with matches wrapped in `>>>` and `<<<`.

## Don't dump whole papers into context

`get_paper_text` returns the entire extracted text of a paper — often 50k+ characters of
OCR'd PDF, including the reference list. Prefer `search_paper(query, paper_id)`, which
returns targeted chunks from the same text. Reach for `get_paper_text` only when the user
explicitly asks for the full text, or when a genuinely whole-document task (summarizing
the complete argument, extracting every equation) can't be served by several targeted
searches.

`search_papers` and `search_paper` leave out reference lists, though a few may slip through.
`keyword_search` includes them, so a hit on a term may come from a citation in the
bibliography rather than the paper's own content. Check the
snippet before claiming a paper "discusses" something.

## Reporting results

Cite as **title (#paper_id, PDF p. N)**, using the `page` of the passage if it has one, so the user can follow up with any tool. Quote the retrieved
passage rather than paraphrasing when the user is asking what a paper actually claims, and
keep passages from different papers clearly attributed — `search_papers` interleaves hits
from across the library, and merging them into one summary silently invents consensus.
