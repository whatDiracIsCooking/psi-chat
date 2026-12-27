# ingest

PDF-to-vector pipeline: extract text, chunk, embed, and store in ChromaDB.

## Modules

| File | Description |
|------|-------------|
| `extract.py` | PDF text extraction via pymupdf with OCR fallback (Tesseract) for scanned/image-only pages and repeating header/footer removal. |
| `identify.py` | Identifies a PDF: content hash, the arXiv ID or DOI printed on its first two pages, title matching, and supplement detection. |
| `chunk.py` | Text chunking with paragraph-first splitting, sentence-boundary fallback, and character-based fallback for text without punctuation. |
| `embed.py` | Embedding via sentence-transformers (`all-MiniLM-L6-v2`) and storage in a ChromaDB `"papers"` collection. Also provides `search()` for RAG queries. |
| `pipeline.py` | Orchestrator: `ingest_paper()` runs extract -> chunk -> embed for one paper (skips extraction if a user-supplied `.txt` already exists). `ingest_all_pending()` processes all un-ingested papers in the database. |

## Text extraction

1. For each page, attempt normal text extraction via `page.get_text("text")`
2. If a page yields fewer than 50 characters, fall back to OCR via `page.get_textpage_ocr()` (requires Tesseract; degrades gracefully if not installed)
3. Strip repeating headers/footers detected across pages
4. If a user-supplied `.txt` file already exists in `data/texts/{paper_id}.txt`, extraction is skipped entirely — place a `.txt` alongside the PDF in `raw_pdf/` or directly in `data/texts/` to override

## Chunking strategy

1. Split on double-newlines (paragraph boundaries)
2. If a paragraph exceeds `chunk_size`, split on sentence boundaries (`.!?` followed by whitespace)
3. If no sentence boundaries exist, fall back to fixed-width character slicing
4. Overlap of 200 chars between chunks; chunks < 50 chars are dropped

## ChromaDB layout

- Single collection: `"papers"`
- Chunk IDs: `"{paper_id}_{chunk_index}"`
- Metadata per chunk: `paper_id`, `title`, `arxiv_id`, `doi`, `year`, `chunk_index`
- Uses `upsert()` for idempotent re-ingestion
