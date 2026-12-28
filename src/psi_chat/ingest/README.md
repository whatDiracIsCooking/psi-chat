# ingest

PDF-to-vector pipeline: extract text, chunk, embed, and store in ChromaDB.

## Modules

| File | Description |
|------|-------------|
| `extract.py` | PDF text extraction via pymupdf with OCR fallback (Tesseract) for scanned/image-only pages and repeating header/footer removal. |
| `identify.py` | Identifies a PDF: content hash, the arXiv ID or DOI printed on its first two pages, title matching, and supplement detection. |
| `chunk.py` | Text chunking with paragraph-first splitting, sentence-boundary fallback, and character-based fallback for text without punctuation. Also `is_reference_list()`, which hybrid search uses to skip bibliographies. |
| `pages.py` | Finds the PDF page of each chunk by matching its word triples with the pages' text, in document order. Works for MinerU text too. |
| `embed.py` | Embedding via sentence-transformers (`all-MiniLM-L6-v2`) and storage in a ChromaDB `"papers"` collection. Also provides `search()`, the semantic half of hybrid search. |
| `mineru.py` | Optional PDF-to-Markdown conversion through MinerU's command line, for `psi convert` and `psi ingest paper --mineru`. Cleans the output for indexing: images become `[image]`, bold marks and spare spaces in LaTeX are dropped. |
| `pipeline.py` | Orchestrator: `ingest_paper()` runs extract -> chunk -> embed for one paper and fills the full-text indexes and page numbers (skips extraction if a user-supplied `.txt` already exists). `ingest_all_pending()` processes all un-ingested papers in the database. |

## Text extraction

1. For each page, attempt normal text extraction via `page.get_text("text")`
2. If a page yields fewer than 50 characters, or mostly control codes, fall back to OCR via `page.get_textpage_ocr()` at 300 dpi, with pages in parallel (requires Tesseract; degrades gracefully if not installed)
3. Strip repeating headers/footers detected across pages
4. If a user-supplied `.txt` file already exists in `data/texts/{paper_id}.txt`, extraction is skipped entirely — place a `.txt` alongside the PDF in `raw_pdf/` or directly in `data/texts/` to override

## Chunking strategy

1. Split on double-newlines (paragraph boundaries)
2. If a paragraph exceeds `chunk_size`, split on sentence boundaries (`.!?` followed by whitespace)
3. If no sentence boundaries exist, fall back to fixed-width character slicing
4. Tables and display equations are never split, so their chunks can exceed `chunk_size`; a table stays with the caption above it
5. Overlap of 200 chars between chunks; chunks < 50 chars are dropped

## Embedding equations

Chunks with LaTeX or HTML tables are embedded as plain prose (`embedding_text()`), because
the default model reads only 256 tokens and equations would crowd out the words. The stored
chunk, which search returns, keeps its equations.

## ChromaDB layout

- Single collection: `"papers"`
- Chunk IDs: `"{paper_id}_{chunk_index}"`
- Metadata per chunk: `paper_id`, `title`, `arxiv_id`, `doi`, `year`, `chunk_index`
- Uses `upsert()` for idempotent re-ingestion
