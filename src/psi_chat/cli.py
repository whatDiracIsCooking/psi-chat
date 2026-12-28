"""Click CLI entry point for psi-chat."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from pathlib import Path

import click

from .config import (
    CHROMA_PATH,
    DATA_DIR,
    EMBEDDING_MODEL,
    MCP_PORT,
    PDF_DIR,
    RERANKER_MODEL,
    S2_API_KEY,
    SQLITE_PATH,
    TEXT_DIR,
    UNPAYWALL_EMAIL,
    safe_filename,
)
from .graph.db import has_citations_table, init_db
from .ingest.mineru import TIERS as MINERU_TIERS

logging.basicConfig(level=logging.INFO, format="%(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("sentence_transformers").setLevel(logging.WARNING)
logging.getLogger("chromadb").setLevel(logging.WARNING)
log = logging.getLogger(__name__)


@click.group()
@click.pass_context
def cli(ctx):
    """psi-chat: download, manage, and chat with scientific papers."""
    ctx.ensure_object(dict)
    if ctx.invoked_subcommand != "convert":  # runs on the host, away from the library
        ctx.obj["db"] = init_db(SQLITE_PATH)


class _SkipLink(Exception):
    """Internal sentinel: metadata lookup disabled via --no-link."""


def _read_id_file(path: str) -> list[str]:
    """Read identifiers from a file, one per line. Skip blanks and # comments."""
    ids = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                ids.append(line)
    return ids


def _abs_pdf(pdf_path: str) -> Path:
    """Resolve a stored pdf_path, which is normally relative to the data directory."""
    path = Path(pdf_path)
    return path if path.is_absolute() else DATA_DIR / path


def _backfill_hashes(db) -> None:
    """Hash the PDFs of papers added before content hashes were recorded."""
    from .ingest.identify import file_sha256

    rows = db.execute(
        "SELECT id, pdf_path FROM papers WHERE pdf_sha256 IS NULL AND pdf_path IS NOT NULL"
    ).fetchall()
    for row in rows:
        pdf = _abs_pdf(row["pdf_path"])
        if pdf.is_file():
            db.execute("UPDATE papers SET pdf_sha256=? WHERE id=?", (file_sha256(pdf), row["id"]))
    db.commit()


def _find_duplicate(db, pdf: Path, sha256: str, ids: dict, title: str, pages: list[str]):
    """Find the library paper a PDF duplicates. Returns (paper_id, reason) or None."""
    from .graph.queries import find_by_identifier
    from .ingest.identify import title_matches

    row = db.execute("SELECT id FROM papers WHERE pdf_sha256 = ?", (sha256,)).fetchone()
    if row:
        return row["id"], "same file"

    # The title check guards against an identifier that belongs to a cited paper.
    known = find_by_identifier(db, **ids)
    if known and known["pdf_path"] and title_matches(known["title"], title, pages):
        return known["id"], f"same paper, {ids['arxiv_id'] or ids['doi']}"

    # A paper whose stored PDF is missing has no hash, so its name is all there is.
    for row in db.execute(
        "SELECT id, pdf_path FROM papers WHERE pdf_sha256 IS NULL AND pdf_path IS NOT NULL"
    ):
        if Path(row["pdf_path"]).name == safe_filename(pdf.name):
            return row["id"], "same file name"
    return None


def _library_dest(pdf: Path, sha256: str) -> Path:
    """Where to store a PDF, numbering the name if a different file already has it."""
    from .ingest.identify import file_sha256

    dest = first = PDF_DIR / safe_filename(pdf.name)
    n = 2
    while dest.exists() and file_sha256(dest) != sha256:
        dest = first.with_name(f"{first.stem}-{n}{first.suffix}")
        n += 1
    return dest


def _lookup(title: str, ids: dict, pages: list[str]) -> tuple[dict | None, bool]:
    """Look a PDF's metadata up by identifier, then by title.

    arXiv and Crossref are asked first, Semantic Scholar only if they find nothing. A
    result is used only if its title matches the PDF. One found by title must also have an
    author named in the PDF, since a book review carries the book's title. Returns (match,
    wrong_id), where wrong_id means the identifiers belong to some other paper. Raises if
    nothing matched but a lookup failed, so the caller can suggest a retry.
    """
    from .downloader.crossref import search_crossref_by_title
    from .downloader.metadata import fetch_metadata
    from .downloader.semantic_scholar import search_s2_by_title
    from .ingest.identify import author_matches, title_matches

    def matches(result):
        # A subtitle is not always printed next to the title, so either form will do.
        titles = (result.get("title"), result.get("main_title"))
        return any(title_matches(t, title, pages) for t in titles if t)

    def search_s2(query):
        result = asyncio.run(search_s2_by_title(query, api_key=S2_API_KEY))
        return [result] if result else []

    wrong_id = False
    error = None
    for id_type, value in (("arxiv", ids["arxiv_id"]), ("doi", ids["doi"])):
        if not value:
            continue
        try:
            result = asyncio.run(fetch_metadata(id_type, value, S2_API_KEY))
        except Exception as e:  # noqa: BLE001 - any failure means try the next source
            error = e
            continue
        if result and matches(result):
            return result, False
        wrong_id = wrong_id or bool(result)

    for search in (lambda q: asyncio.run(search_crossref_by_title(q)), search_s2):
        try:
            results = search(title)
        except Exception as e:  # noqa: BLE001 - any failure means try the next source
            error = e
            continue
        for result in results:
            if matches(result) and author_matches(result.get("authors") or [], pages):
                return result, wrong_id

    if error and not wrong_id:
        raise error
    return None, wrong_id


def _match_label(match: dict) -> str:
    """Describe a match, e.g. 'Crossref: 10.1021/acs.jctc.0c00768'."""
    ids = {"arXiv": "arxiv_id", "Crossref": "doi"}
    return f"{match['provider']}: {match[ids.get(match['provider'], 's2_id')]}"


def _add_single(db, identifier, do_ingest):
    """Add a single paper by identifier. Returns (paper_id, title) or raises."""
    from .downloader.resolve import resolve_and_download
    from .graph.queries import find_by_identifier
    from .ingest.identify import file_sha256

    metadata = asyncio.run(
        resolve_and_download(
            identifier,
            pdf_dir=PDF_DIR,
            s2_api_key=S2_API_KEY,
            unpaywall_email=UNPAYWALL_EMAIL,
        )
    )

    authors_json = json.dumps(metadata.get("authors", []))
    s2_id = metadata.get("s2_id") or None
    pdf_path = metadata.get("pdf_path")
    if pdf_path:
        pdf_path = str(Path(pdf_path).relative_to(DATA_DIR) if Path(pdf_path).is_absolute() else pdf_path)

    existing = None
    if s2_id:
        existing = db.execute("SELECT * FROM papers WHERE s2_id = ?", (s2_id,)).fetchone()
    if not existing:
        existing = find_by_identifier(
            db, arxiv_id=metadata.get("arxiv_id") or "", doi=metadata.get("doi") or ""
        )

    # Keep the PDF a paper already has: its text and embeddings came from that file.
    if existing and existing["pdf_path"] and _abs_pdf(existing["pdf_path"]).is_file():
        downloaded, pdf_path = pdf_path, existing["pdf_path"]
        in_use = db.execute("SELECT 1 FROM papers WHERE pdf_path = ?", (downloaded,)).fetchone()
        if downloaded and not in_use:
            _abs_pdf(downloaded).unlink(missing_ok=True)
    pdf_sha256 = None
    if pdf_path and _abs_pdf(pdf_path).is_file():
        pdf_sha256 = file_sha256(_abs_pdf(pdf_path))

    if existing:
        paper_id = existing["id"]
        db.execute(
            "UPDATE papers SET title=?, authors=COALESCE(NULLIF(?, '[]'), authors), "
            "abstract=COALESCE(NULLIF(?, ''), abstract), year=COALESCE(?, year), "
            "doi=COALESCE(NULLIF(?, ''), doi), arxiv_id=COALESCE(NULLIF(?, ''), arxiv_id), "
            "s2_id=COALESCE(?, s2_id), pdf_path=COALESCE(?, pdf_path), "
            "pdf_sha256=COALESCE(?, pdf_sha256), source=? WHERE id=?",
            (
                metadata.get("title"),
                authors_json,
                metadata.get("abstract"),
                metadata.get("year"),
                metadata.get("doi"),
                metadata.get("arxiv_id"),
                s2_id,
                pdf_path,
                pdf_sha256,
                metadata.get("source"),
                paper_id,
            ),
        )
        db.commit()
        click.echo(f"Updated paper #{paper_id}: {metadata['title']}")
    else:
        cursor = db.execute(
            "INSERT INTO papers (s2_id, arxiv_id, doi, title, authors, abstract, year, pdf_path, "
            "pdf_sha256, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                s2_id,
                metadata.get("arxiv_id"),
                metadata.get("doi"),
                metadata.get("title"),
                authors_json,
                metadata.get("abstract"),
                metadata.get("year"),
                pdf_path,
                pdf_sha256,
                metadata.get("source"),
            ),
        )
        db.commit()
        paper_id = cursor.lastrowid
        click.echo(f"Added paper #{paper_id}: {metadata['title']}")

    if pdf_path:
        click.echo(f"  PDF: {pdf_path}")
    else:
        click.echo("  No PDF downloaded.")

    if do_ingest and pdf_path:
        from .ingest.pipeline import ingest_paper

        abs_pdf = DATA_DIR / pdf_path if not Path(pdf_path).is_absolute() else Path(pdf_path)
        result = ingest_paper(paper_id, abs_pdf, TEXT_DIR, CHROMA_PATH, metadata, EMBEDDING_MODEL, db_conn=db)
        db.execute("UPDATE papers SET text_path=?, ingested=1 WHERE id=?", (result["text_path"], paper_id))
        db.commit()
        click.echo(f"  Ingested: {result['num_chunks']} chunks")


@cli.command()
@click.argument("identifier", required=False)
@click.option("--from-file", "id_file", type=click.Path(exists=True), help="File with one identifier per line.")
@click.option("--ingest/--no-ingest", default=True, help="Auto-ingest after download.")
@click.pass_context
def add(ctx, identifier, id_file, ingest):
    """Add a paper by identifier (arxiv:ID, doi:DOI, or s2:ID).

    Use --from-file to add multiple papers from a text file (one identifier per line).
    """
    db = ctx.obj["db"]

    if not identifier and not id_file:
        raise click.UsageError("Provide an identifier or --from-file.")

    identifiers = [identifier] if identifier else _read_id_file(id_file)

    for i, ident in enumerate(identifiers):
        if i > 0:
            click.echo("")
        try:
            _add_single(db, ident, ingest)
        except Exception as e:
            click.echo(f"Error adding '{ident}': {e}", err=True)
            if len(identifiers) == 1:
                raise SystemExit(1)


@cli.command()
@click.argument("source", type=click.Path(exists=True))
@click.option("--raw-pdf", "raw_pdf_dir", type=click.Path(), default="raw_pdf", help="Target raw_pdf directory.")
@click.option("--ingest/--no-ingest", default=True, help="Auto-ingest new papers after import.")
@click.pass_context
def sync(ctx, source, raw_pdf_dir, ingest):
    """Sync PDFs from a source directory into raw_pdf and import new ones.

    Copies any .pdf (and companion .txt) files from SOURCE that aren't already
    in the raw_pdf directory, then imports them into the library.
    """
    import shutil

    src = Path(source)
    dst = Path(raw_pdf_dir)
    dst.mkdir(parents=True, exist_ok=True)

    src_pdfs = sorted(src.glob("*.pdf")) if src.is_dir() else [src]
    if not src_pdfs:
        click.echo("No PDFs found in source.")
        return

    existing_names = {f.name for f in dst.glob("*.pdf")}
    new_pdfs = [p for p in src_pdfs if p.name not in existing_names]

    if not new_pdfs:
        click.echo("All PDFs already in raw_pdf — nothing to sync.")
        return

    click.echo(f"Syncing {len(new_pdfs)} new PDF(s) to {dst}...")
    for pdf in new_pdfs:
        shutil.copy2(str(pdf), str(dst / pdf.name))
        click.echo(f"  Copied {pdf.name}")

        companion_txt = pdf.with_suffix(".txt")
        if companion_txt.exists():
            shutil.copy2(str(companion_txt), str(dst / companion_txt.name))
            click.echo(f"  Copied {companion_txt.name}")

    click.echo(f"\nImporting new paper(s)...")
    ctx.invoke(import_local, path=str(dst), ingest=ingest)


@cli.command("import-local")
@click.argument("path", type=click.Path(exists=True))
@click.option("--ingest/--no-ingest", default=True, help="Auto-ingest after import.")
@click.option(
    "--link/--no-link",
    default=True,
    help="Look up each paper's metadata by arXiv ID, DOI or title. Use --no-link to import "
    "without network access, then run 'psi papers link-all' later.",
)
@click.pass_context
def import_local(ctx, path, ingest, link):
    """Import a local PDF or directory of PDFs.

    Skips PDFs already in the library, whatever their file name. Looks up
    metadata by the arXiv ID or DOI printed in the PDF, else by title, on arXiv and
    Crossref, then Semantic Scholar. A companion .txt file alongside the PDF
    overrides text extraction.
    """
    import shutil

    from .graph.queries import apply_match
    from .ingest.extract import extract_title
    from .ingest.identify import file_sha256, find_identifiers, front_pages, is_supplement
    from .ingest.pipeline import ingest_paper as _ingest_paper

    db = ctx.obj["db"]
    p = Path(path)
    pdfs = sorted(p.glob("*.pdf")) if p.is_dir() else [p]

    if not pdfs:
        click.echo("No PDFs found.")
        return

    if p.is_dir():
        pdf_stems = {pdf.stem for pdf in pdfs}
        for txt in sorted(p.glob("*.txt")):
            if txt.stem not in pdf_stems:
                click.echo(f"  Warning: {txt.name} has no matching PDF — skipped")

    _backfill_hashes(db)

    for pdf in pdfs:
        try:
            title = extract_title(pdf)
        except Exception:
            log.debug("Title extraction failed for %s", pdf.name, exc_info=True)
            title = ""
        if not title:
            title = pdf.stem.replace("_", " ").replace("-", " ")

        sha256 = file_sha256(pdf)
        pages = front_pages(pdf)
        supplement = is_supplement(title, pdf.stem)
        # A supplement may print its parent paper's DOI, which is not its own.
        ids = find_identifiers([] if supplement else pages)

        duplicate = _find_duplicate(db, pdf, sha256, ids, title, pages)
        if duplicate:
            dup_id, reason = duplicate
            click.echo(f"  Skipping {pdf.name} (already imported as #{dup_id}: {reason})")
            continue

        PDF_DIR.mkdir(parents=True, exist_ok=True)
        dest = _library_dest(pdf, sha256)
        if not dest.exists():
            shutil.copy2(str(pdf), str(dest))

        rel_pdf = str(dest.relative_to(DATA_DIR))
        cursor = db.execute(
            "INSERT INTO papers (title, arxiv_id, doi, pdf_path, pdf_sha256, source) "
            "VALUES (?, NULLIF(?, ''), NULLIF(?, ''), ?, ?, 'local')",
            (title, ids["arxiv_id"], ids["doi"], rel_pdf, sha256),
        )
        db.commit()
        paper_id = cursor.lastrowid
        click.echo(f"Imported #{paper_id}: {title[:70]}")

        found = None
        try:
            if not link:
                raise _SkipLink
            if supplement:
                click.echo("  Supplement: not linked. Use 'psi papers link' to set it by hand.")
                raise _SkipLink

            match, wrong_id = _lookup(title, ids, pages)
            if wrong_id:
                click.echo("  Ignoring the identifier in the PDF: it belongs to another paper.")
                ids = {"arxiv_id": "", "doi": ""}
                db.execute("UPDATE papers SET arxiv_id=NULL, doi=NULL WHERE id=?", (paper_id,))
                db.commit()
            if match:
                other = apply_match(db, paper_id, match)
                if other:
                    click.echo(f"  Not linked: #{other} is already linked to {_match_label(match)}")
                else:
                    found = match
                    click.echo(f"  Linked to {_match_label(match)}")
            else:
                click.echo("  No match found; authors and year not filled in.")
        except _SkipLink:
            pass
        except Exception as e:
            click.echo(
                f"  Metadata lookup failed ({e}). "
                "Run 'psi papers link-all' later to retry.",
                err=True,
            )

        companion_txt = pdf.with_suffix(".txt")
        if companion_txt.exists():
            TEXT_DIR.mkdir(parents=True, exist_ok=True)
            txt_dest = TEXT_DIR / f"{paper_id}.txt"
            shutil.copy2(str(companion_txt), str(txt_dest))
            click.echo(f"  Using companion text: {companion_txt.name}")

        if ingest:
            metadata = {"title": title, **ids, "year": None}
            if found:
                metadata.update({
                    "arxiv_id": found.get("arxiv_id") or ids["arxiv_id"],
                    "doi": found.get("doi") or ids["doi"],
                    "year": found.get("year"),
                })
            result = _ingest_paper(paper_id, dest, TEXT_DIR, CHROMA_PATH, metadata, EMBEDDING_MODEL, db_conn=db)
            db.execute("UPDATE papers SET text_path=?, ingested=1 WHERE id=?", (result["text_path"], paper_id))
            db.commit()
            click.echo(f"  Ingested: {result['num_chunks']} chunks")

    click.echo("Done.")


@cli.command()
@click.argument(
    "pdfs", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path)
)
@click.option(
    "--tier",
    type=click.Choice(MINERU_TIERS),
    default="standard",
    help="MinerU quality tier. 'basic' is faster but makes plausible-looking formula errors.",
)
@click.option("--force", is_flag=True, help="Overwrite an existing .txt file.")
def convert(pdfs, tier, force):
    """Convert PDFs to text with LaTeX equations, using MinerU.

    Writes a .txt next to each PDF. 'psi import-local' picks it up for a new paper;
    for one already in the library use 'psi ingest paper ID --text-file FILE'.
    Needs MinerU. For a paper in a Docker library, 'docker compose run --rm convert ID'
    converts and ingests in one step instead.
    """
    from .ingest.mineru import MinerUError, convert_pdf

    failed = False
    for pdf in pdfs:
        dest = pdf.with_suffix(".txt")
        if dest.exists() and not force:
            click.echo(f"Skipping {pdf.name}: {dest.name} exists (use --force to overwrite)")
            continue
        click.echo(f"Converting {pdf.name}...")
        try:
            text = convert_pdf(pdf, tier)
        except MinerUError as e:
            click.echo(str(e), err=True)
            failed = True
            continue
        dest.write_text(text, encoding="utf-8")
        click.echo(f"Wrote {dest} ({len(text)} characters)")
    if failed:
        raise SystemExit(1)


@cli.group()
def ingest():
    """Ingest pipeline commands."""
    pass


def _clear_ingested(db, paper_id: int) -> None:
    """Delete a paper's extracted text, embeddings and keyword index."""
    text_path = TEXT_DIR / f"{paper_id}.txt"
    if text_path.exists():
        text_path.unlink()

    try:
        from .ingest.embed import get_chroma_client

        client = get_chroma_client(CHROMA_PATH)
        collection = client.get_collection("papers")
        existing = collection.get(where={"paper_id": paper_id})
        if existing["ids"]:
            collection.delete(ids=existing["ids"])
    except Exception:
        pass

    from .graph.chunks import delete_chunks

    delete_chunks(db, paper_id)
    db.execute("DELETE FROM papers_fts WHERE rowid = ?", (paper_id,))
    db.execute("UPDATE papers SET ingested=0 WHERE id=?", (paper_id,))
    db.commit()
    click.echo(f"Cleared existing data for paper #{paper_id}")


@ingest.command("paper")
@click.argument("paper_id", type=int)
@click.option("--force", is_flag=True, help="Re-extract and re-embed even if already ingested.")
@click.option(
    "--text-file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Replace the paper's text with this file, e.g. one written by 'psi convert'.",
)
@click.option(
    "--mineru",
    is_flag=True,
    help="Replace the paper's text with a MinerU conversion of its PDF. Needs MinerU: "
    "'docker compose run --rm convert ID' has it.",
)
@click.option(
    "--tier",
    type=click.Choice(MINERU_TIERS),
    default="standard",
    help="MinerU quality tier, with --mineru.",
)
@click.pass_context
def ingest_paper_cmd(ctx, paper_id, force, text_file, mineru, tier):
    """Ingest a specific paper by ID."""
    from .ingest.pipeline import ingest_paper as _ingest_paper

    if text_file and mineru:
        raise click.UsageError("--text-file and --mineru cannot be used together.")

    db = ctx.obj["db"]
    row = db.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if not row:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)
    if not row["pdf_path"]:
        click.echo(f"Paper #{paper_id} has no PDF.", err=True)
        raise SystemExit(1)

    # Get the new text before clearing the old, so a failure loses nothing.
    new_text = None
    if text_file:
        try:
            new_text = text_file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            click.echo(f"{text_file} is not UTF-8 text.", err=True)
            raise SystemExit(1)
        if not new_text.strip():
            click.echo(f"{text_file} is empty.", err=True)
            raise SystemExit(1)
    elif mineru:
        from .ingest.mineru import MinerUError, convert_pdf

        pdf = _abs_pdf(row["pdf_path"])
        if not pdf.is_file():
            click.echo(f"PDF not found: {pdf}", err=True)
            raise SystemExit(1)
        click.echo(f"Converting paper #{paper_id}: {row['title']}")
        try:
            new_text = convert_pdf(pdf, tier)
        except MinerUError as e:
            click.echo(str(e), err=True)
            raise SystemExit(1)

    if force or new_text is not None:
        _clear_ingested(db, paper_id)
    if new_text is not None:
        TEXT_DIR.mkdir(parents=True, exist_ok=True)
        (TEXT_DIR / f"{paper_id}.txt").write_text(new_text, encoding="utf-8")

    pdf_path = Path(row["pdf_path"])
    if not pdf_path.is_absolute():
        pdf_path = DATA_DIR / pdf_path

    metadata = {"title": row["title"], "arxiv_id": row["arxiv_id"] or "", "doi": row["doi"] or "", "year": row["year"]}
    result = _ingest_paper(paper_id, pdf_path, TEXT_DIR, CHROMA_PATH, metadata, EMBEDDING_MODEL, db_conn=db)
    db.execute("UPDATE papers SET text_path=?, ingested=1 WHERE id=?", (result["text_path"], paper_id))
    db.commit()
    click.echo(f"Ingested paper #{paper_id}: {result['num_chunks']} chunks")


@ingest.command("all")
@click.pass_context
def ingest_all_cmd(ctx):
    """Ingest all papers with PDFs that haven't been ingested."""
    from .ingest.pipeline import ingest_all_pending

    db = ctx.obj["db"]
    count = ingest_all_pending(db, DATA_DIR, CHROMA_PATH, EMBEDDING_MODEL)
    click.echo(f"Ingested {count} papers.")


@ingest.command("pages")
@click.pass_context
def ingest_pages_cmd(ctx):
    """Find page numbers for papers ingested before search results had them.

    Matches the stored passages with the PDFs, so no text or embedding changes. Scanned
    PDFs need OCR, which takes a few minutes for a book.
    """
    from .graph.chunks import get_chunks, papers_without_pages, set_pages
    from .ingest.pipeline import find_pages
    from .search import backfill_chunks

    db = ctx.obj["db"]
    backfill_chunks(db, CHROMA_PATH)
    rows = papers_without_pages(db)
    done = 0
    for row in rows:
        chunks = get_chunks(db, row["id"])
        located = find_pages(list(chunks.values()), _abs_pdf(row["pdf_path"]))
        found = sum(page is not None for page in located)
        if found:
            set_pages(db, row["id"], dict(zip(chunks, located)))
            done += 1
        click.echo(f"#{row['id']}: {found}/{len(chunks)} passages  {row['title'][:70]}")
    click.echo(f"Added page numbers to {done} of {len(rows)} papers.")


@cli.command()
@click.argument("query")
@click.option("--top-k", default=5, help="Number of results.")
@click.option("--paper-id", type=int, default=None, help="Restrict to a specific paper.")
@click.option(
    "--mode",
    type=click.Choice(["hybrid", "semantic", "keyword"]),
    default="hybrid",
    help="hybrid merges the semantic and keyword rankings and reranks them; "
    "keyword alone lists papers.",
)
@click.pass_context
def search(ctx, query, top_k, paper_id, mode):
    """Search papers by semantic similarity, keywords, or both."""
    if mode == "keyword":
        from .graph.queries import search_fulltext

        db = ctx.obj["db"]
        results = search_fulltext(db, query, limit=top_k)
        if not results:
            click.echo("No results found.")
            return
        for i, r in enumerate(results, 1):
            click.echo(f"\n--- Result {i} ---")
            click.echo(f"Paper: {r.get('title', 'Unknown')} (ID: {r['id']})")
            snippet = r.get("snippet", "")
            if snippet:
                click.echo(snippet)
        return

    if mode == "hybrid":
        from .search import backfill_chunks, hybrid_search

        db = ctx.obj["db"]
        backfill_chunks(db, CHROMA_PATH)
        results = hybrid_search(
            db,
            query,
            CHROMA_PATH,
            EMBEDDING_MODEL,
            top_k=top_k,
            paper_id=paper_id,
            reranker_model=RERANKER_MODEL,
        )
    else:
        results = _semantic_passages(query, top_k, paper_id)

    if not results:
        click.echo("No results found.")
        return

    for i, r in enumerate(results, 1):
        found_by = " + ".join(r["matched_by"]) if mode == "hybrid" else f"{r['score']:.3f}"
        click.echo(f"\n--- Result {i} ({found_by}) ---")
        page = f", PDF page {r['page']}" if r.get("page") else ""
        click.echo(f"Paper: {r['title']} (ID: {r['paper_id']}{page})")
        click.echo(r["text"][:300])


def _semantic_passages(query: str, top_k: int, paper_id: int | None = None) -> list[dict]:
    """Search by embeddings alone, as passages with their paper's title and ID."""
    from .ingest.embed import search as _search

    where = {"paper_id": paper_id} if paper_id else None
    return [
        {
            "text": r["text"],
            "score": r["score"],
            "title": r["metadata"].get("title", "Unknown"),
            "paper_id": r["metadata"].get("paper_id"),
            "chunk_index": r["metadata"].get("chunk_index"),
        }
        for r in _search(query, CHROMA_PATH, EMBEDDING_MODEL, top_k=top_k, where=where)
    ]


@cli.command()
@click.argument("questions", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.pass_context
def benchmark(ctx, questions):
    """Compare search methods on questions with known answers.

    Shows semantic-only search, hybrid search without the reranker, and with it.

    QUESTIONS is a JSON file; see benchmark/README.md for the format.
    """
    from .benchmark import DEPTH, TOP, load_questions, run, summarize
    from .graph.chunks import get_page
    from .search import backfill_chunks, hybrid_search

    db = ctx.obj["db"]
    backfill_chunks(db, CHROMA_PATH)
    searchers = {
        "semantic": lambda q: [
            {**r, "page": get_page(db, r["paper_id"], r["chunk_index"])}
            for r in _semantic_passages(q, DEPTH)
        ],
        "hybrid": lambda q: hybrid_search(db, q, CHROMA_PATH, EMBEDDING_MODEL, top_k=DEPTH),
    }
    if RERANKER_MODEL:
        searchers["reranked"] = lambda q: hybrid_search(
            db, q, CHROMA_PATH, EMBEDDING_MODEL, top_k=DEPTH, reranker_model=RERANKER_MODEL
        )
    try:
        rows, missing = run(db, load_questions(questions), searchers)
    except ValueError as e:  # includes malformed JSON
        raise click.ClickException(f"{questions}: {e}")
    for ref in missing:
        click.echo(f"Not in the library: {ref}", err=True)
    if not rows:
        raise click.ClickException("None of the expected papers are in the library.")

    click.echo(f"Rank of the first correct passage (- = not in the top {DEPTH})")
    columns = "".join(f"{name:>10}" for name in searchers)
    click.echo(f"{columns}  question")
    for row in rows:
        ranks = "".join(f"{row['scores'][n]['first_rank'] or '-':>10}" for n in searchers)
        click.echo(f"{ranks}  {row['question']}")

    first = {"first": "Correct passage first", "hit": f"Correct passage in the top {TOP}"}
    last = {
        "references": f"Top-{TOP} passages that are reference lists",
        "mrr": "Mean reciprocal rank (1 = always first)",
    }
    papers_only = {
        "precision": f"Top-{TOP} passages from expected papers",
        "coverage": f"Expected papers found in the top {DEPTH}",
    }
    for title, exact, labels in (
        ("find the right papers", False, first | papers_only | last),
        ("find the right page", True, first | last),
    ):
        group = [row for row in rows if row["exact"] == exact]
        if not group:
            continue
        totals = {name: summarize(group, name) for name in searchers}
        heading = f"{len(group)} questions: {title}"
        click.echo(f"\n{heading:<44}{columns}")
        for key, label in labels.items():
            fmt = ".2f" if key == "mrr" else ".0%"
            values = "".join(f"{totals[name][key]:>10{fmt}}" for name in searchers)
            click.echo(f"{label:<44}{values}")


@cli.group()
def papers():
    """Paper management commands."""
    pass


@papers.command("list")
@click.option("--year", type=int, default=None, help="Filter by year.")
@click.option("--tag", default=None, help="Filter by tag.")
@click.option("--format", "fmt", type=click.Choice(["table", "json"]), default="table")
@click.pass_context
def papers_list(ctx, year, tag, fmt):
    """List all papers in the library."""
    from .graph.queries import list_papers

    db = ctx.obj["db"]
    rows = list_papers(db, year=year, tag=tag)

    if not rows:
        click.echo("No papers found.")
        return

    if fmt == "json":
        click.echo(json.dumps(rows, indent=2, default=str))
        return

    click.echo(f"{'ID':>4}  {'Year':>4}  {'Ing':>3}  Title")
    click.echo("-" * 70)
    for p in rows:
        ing = "yes" if p.get("ingested") else "no"
        title = (p.get("title") or "")[:50]
        click.echo(f"{p['id']:>4}  {p.get('year') or '':>4}  {ing:>3}  {title}")


@papers.command("show")
@click.argument("paper_id", type=int)
@click.pass_context
def papers_show(ctx, paper_id):
    """Show detailed info for a paper."""
    from .graph.queries import get_paper, get_tags

    db = ctx.obj["db"]
    p = get_paper(db, paper_id)
    if not p:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)

    click.echo(f"ID:       {p['id']}")
    click.echo(f"Title:    {p['title']}")
    authors = p.get("authors", [])
    if isinstance(authors, list):
        click.echo(f"Authors:  {', '.join(authors)}")
    click.echo(f"Year:     {p.get('year', 'N/A')}")
    click.echo(f"arXiv:    {p.get('arxiv_id') or 'N/A'}")
    click.echo(f"DOI:      {p.get('doi') or 'N/A'}")
    click.echo(f"S2 ID:    {p.get('s2_id') or 'N/A'}")
    click.echo(f"PDF:      {p.get('pdf_path') or 'N/A'}")
    click.echo(f"Ingested: {'yes' if p.get('ingested') else 'no'}")
    paper_tags = get_tags(db, paper_id)
    if paper_tags:
        click.echo(f"Tags:     {', '.join(paper_tags)}")
    if p.get("abstract"):
        click.echo(f"\nAbstract:\n{p['abstract']}")


@papers.command("remove")
@click.argument("paper_id", type=int)
@click.pass_context
def papers_remove(ctx, paper_id):
    """Remove a paper and its associated files."""
    from .graph.queries import get_paper

    db = ctx.obj["db"]
    p = get_paper(db, paper_id)
    if not p:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)

    if p.get("pdf_path"):
        pdf = DATA_DIR / p["pdf_path"] if not Path(p["pdf_path"]).is_absolute() else Path(p["pdf_path"])
        if pdf.exists():
            pdf.unlink()

    if p.get("text_path"):
        txt = Path(p["text_path"])
        if not txt.is_absolute():
            txt = DATA_DIR / txt
        if txt.exists():
            txt.unlink()

    try:
        from .ingest.embed import get_chroma_client

        client = get_chroma_client(CHROMA_PATH)
        collection = client.get_collection("papers")
        existing = collection.get(where={"paper_id": paper_id})
        if existing["ids"]:
            collection.delete(ids=existing["ids"])
    except Exception:
        pass

    # Databases from before the citation graph was removed still have this table, and
    # its foreign keys would block the delete.
    if has_citations_table(db):
        db.execute(
            "DELETE FROM citations WHERE citing_paper_id = ? OR cited_paper_id = ?",
            (paper_id, paper_id),
        )
    db.execute("DELETE FROM papers WHERE id = ?", (paper_id,))
    db.commit()
    click.echo(f"Removed paper #{paper_id}: {p['title']}")


@papers.command("link")
@click.argument("paper_id", type=int)
@click.argument("identifier")
@click.pass_context
def papers_link(ctx, paper_id, identifier):
    """Link a paper to an external identifier (arxiv:ID, doi:DOI, s2:ID)."""
    from .downloader.metadata import fetch_metadata
    from .downloader.resolve import _parse_identifier, _validate_identifier
    from .graph.queries import get_paper

    db = ctx.obj["db"]
    p = get_paper(db, paper_id)
    if not p:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)

    id_type, id_value = _parse_identifier(identifier)
    _validate_identifier(id_type, id_value)

    found = asyncio.run(fetch_metadata(id_type, id_value, S2_API_KEY))
    if not found:
        click.echo(f"Could not find paper: {identifier}", err=True)
        raise SystemExit(1)

    db.execute(
        "UPDATE papers SET s2_id=?, "
        "arxiv_id=COALESCE(NULLIF(?, ''), arxiv_id), "
        "doi=COALESCE(NULLIF(?, ''), doi), "
        "authors=?, abstract=?, title=COALESCE(NULLIF(?, ''), title), "
        "year=COALESCE(?, year) "
        "WHERE id=?",
        (
            found["s2_id"],
            found.get("arxiv_id", ""),
            found.get("doi", ""),
            json.dumps(found.get("authors", [])),
            found.get("abstract", ""),
            found.get("title", ""),
            found.get("year"),
            paper_id,
        ),
    )
    db.commit()
    click.echo(f"Linked paper #{paper_id} to {_match_label(found)}")
    click.echo(f"  Title:  {found.get('title', '')}")
    click.echo(f"  arXiv:  {found.get('arxiv_id') or 'N/A'}")
    click.echo(f"  DOI:    {found.get('doi') or 'N/A'}")


@papers.command("link-all")
@click.pass_context
def papers_link_all(ctx):
    """Look up metadata for papers without authors, by arXiv ID or DOI, else by title.

    Identifiers not in the database yet are read from the paper's PDF.
    """
    from .graph.queries import apply_match
    from .ingest.identify import find_identifiers, front_pages, is_supplement

    db = ctx.obj["db"]
    rows = db.execute(
        "SELECT id, title, arxiv_id, doi, pdf_path, source FROM papers "
        "WHERE COALESCE(s2_id, '') = '' AND COALESCE(authors, '') IN ('', '[]')"
    ).fetchall()

    if not rows:
        click.echo("All papers already have metadata.")
        return

    click.echo(f"Looking up {len(rows)} unlinked papers...")
    linked = 0
    for row in rows:
        pdf = _abs_pdf(row["pdf_path"]) if row["pdf_path"] else None
        if is_supplement(row["title"], pdf.stem if pdf else ""):
            click.echo(f"  #{row['id']}: supplement, skipped — {row['title'][:60]}")
            continue
        pages = front_pages(pdf) if pdf else []
        ids = {"arxiv_id": row["arxiv_id"] or "", "doi": row["doi"] or ""}
        if not any(ids.values()):
            ids = find_identifiers(pages)

        try:
            match, wrong_id = _lookup(row["title"], ids, pages)
        except Exception as e:
            click.echo(f"  #{row['id']}: lookup failed ({e})")
            continue

        if wrong_id:
            # Only a local import's identifiers were guessed from the PDF.
            if row["source"] == "local":
                db.execute("UPDATE papers SET arxiv_id=NULL, doi=NULL WHERE id=?", (row["id"],))
                db.commit()
        elif any(ids.values()):
            db.execute(
                "UPDATE papers SET arxiv_id=NULLIF(?, ''), doi=NULLIF(?, '') WHERE id=?",
                (ids["arxiv_id"], ids["doi"], row["id"]),
            )
            db.commit()

        if not match:
            click.echo(f"  #{row['id']}: no match — {row['title'][:60]}")
            continue

        other = apply_match(db, row["id"], match)
        if other:
            click.echo(f"  #{row['id']}: not linked, #{other} already is — {row['title'][:60]}")
            continue

        linked += 1
        click.echo(f"  #{row['id']}: linked — {match.get('title', '')[:60]}")

    click.echo(f"Done. Linked {linked}/{len(rows)} papers.")


@papers.command("cleanup-citations")
@click.option("--yes", is_flag=True, help="Apply the cleanup. Without it, only report.")
@click.pass_context
def papers_cleanup_citations(ctx, yes):
    """Delete data left over from the removed citation graph.

    Removes placeholder papers that were only created as citation neighbours, and
    drops the old citations table. Papers with a PDF, text or tags are kept.
    """
    from .graph.queries import delete_citation_leftovers, list_citation_stubs

    db = ctx.obj["db"]
    stubs = list_citation_stubs(db)
    has_table = has_citations_table(db)
    if not stubs and not has_table:
        click.echo("Nothing to clean up.")
        return

    for p in stubs:
        click.echo(f"  [{p['id']}] {(p['title'] or '')[:70]}")
    click.echo(f"Placeholder papers: {len(stubs)}")
    click.echo(f"Old citations table: {'present' if has_table else 'absent'}")

    if not yes:
        click.echo("Nothing deleted. Re-run with --yes to apply.")
        return

    removed = delete_citation_leftovers(db)
    click.echo(f"Deleted {removed} placeholder papers and the old citations table.")


@papers.command("export")
@click.option("--format", "fmt", type=click.Choice(["bibtex"]), default="bibtex", help="Export format.")
@click.option("--paper-id", type=int, default=None, help="Export a single paper.")
@click.pass_context
def papers_export(ctx, fmt, paper_id):
    """Export paper metadata (e.g. as BibTeX)."""
    from .export import to_bibtex
    from .graph.queries import get_paper, list_papers

    db = ctx.obj["db"]
    if paper_id is not None:
        p = get_paper(db, paper_id)
        if not p:
            click.echo(f"Paper #{paper_id} not found.", err=True)
            raise SystemExit(1)
        papers_data = [p]
    else:
        papers_data = list_papers(db, limit=10000)

    if not papers_data:
        click.echo("No papers to export.")
        return

    click.echo(to_bibtex(papers_data), nl=False)


def _plan_renames(db, paper_id: int | None) -> tuple[list[tuple], list[tuple]]:
    """Work out standard names. Returns ([(id, old path, new path)], [(id, name, reason)])."""
    from .graph.queries import _row_to_dict
    from .naming import library_stem

    rows = [_row_to_dict(r) for r in db.execute(
        "SELECT * FROM papers WHERE pdf_path IS NOT NULL ORDER BY id"
    )]
    uses = Counter(_abs_pdf(r["pdf_path"]) for r in rows)
    taken = {p.name.lower() for p in [*uses, *PDF_DIR.glob("*")]}

    renames, skipped = [], []
    for row in rows:
        if paper_id is not None and row["id"] != paper_id:
            continue
        old = _abs_pdf(row["pdf_path"])
        stem = library_stem(row, old.stem)
        if not old.is_file():
            skipped.append((row["id"], old.name, "file is missing"))
        elif old.parent != PDF_DIR:
            skipped.append((row["id"], old.name, "stored outside the library"))
        elif uses[old] > 1:
            skipped.append((row["id"], old.name, "file is shared by several papers"))
        elif stem is None:
            skipped.append((row["id"], old.name, "no author, year or title"))
        elif stem != old.stem:
            name, n = f"{stem}.pdf", 2
            while name in taken:
                name, n = f"{stem}-{n}.pdf", n + 1
            taken.add(name)
            renames.append((row["id"], old, old.with_name(name)))
    return renames, skipped


@papers.command("rename")
@click.argument("paper_id", type=int, required=False)
@click.option("--yes", is_flag=True, help="Rename the files. Without it, only show the plan.")
@click.pass_context
def papers_rename(ctx, paper_id, yes):
    """Give library PDFs standard names: author, year, then title.

    For example almlof1982-principles-for-a-direct-scf-approach.pdf. Renames only the
    library's own copies, not the files you imported. Papers without an author and year
    keep their name; run 'psi papers link-all' or 'psi papers link' first.
    """
    db = ctx.obj["db"]
    if paper_id is not None and not db.execute(
        "SELECT 1 FROM papers WHERE id = ?", (paper_id,)
    ).fetchone():
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)

    renames, skipped = _plan_renames(db, paper_id)
    for pid, old, new in renames:
        click.echo(f"  #{pid}: {old.name}\n     -> {new.name}")
    for pid, name, reason in skipped:
        click.echo(f"  #{pid}: kept {name} ({reason})")

    if not renames:
        click.echo("Nothing to rename.")
        return
    if not yes:
        click.echo(f"{len(renames)} to rename. Nothing changed. Re-run with --yes to apply.")
        return

    for pid, old, new in renames:
        # The file moves inside the transaction, so a failure of either undoes both.
        try:
            db.execute(
                "UPDATE papers SET pdf_path=? WHERE id=?", (str(new.relative_to(DATA_DIR)), pid)
            )
            old.rename(new)
            db.commit()
        except Exception:
            db.rollback()
            if new.exists() and not old.exists():
                new.rename(old)
            raise
    click.echo(f"Renamed {len(renames)} PDFs.")


@papers.command("tag")
@click.argument("paper_id", type=int)
@click.argument("tag")
@click.pass_context
def papers_tag(ctx, paper_id, tag):
    """Add a tag to a paper."""
    from .graph.queries import add_tag, get_paper

    db = ctx.obj["db"]
    p = get_paper(db, paper_id)
    if not p:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)

    add_tag(db, paper_id, tag)
    click.echo(f"Tagged paper #{paper_id} with '{tag}'")


@papers.command("untag")
@click.argument("paper_id", type=int)
@click.argument("tag")
@click.pass_context
def papers_untag(ctx, paper_id, tag):
    """Remove a tag from a paper."""
    from .graph.queries import remove_tag

    db = ctx.obj["db"]
    removed = remove_tag(db, paper_id, tag)
    if removed:
        click.echo(f"Removed tag '{tag}' from paper #{paper_id}")
    else:
        click.echo(f"Paper #{paper_id} does not have tag '{tag}'")


@papers.command("update")
@click.argument("paper_id", type=int)
@click.pass_context
def papers_update(ctx, paper_id):
    """Re-fetch a paper's metadata by DOI, arXiv ID or S2 ID.

    The DOI comes first because it names the published version.
    """
    from .downloader.metadata import fetch_metadata
    from .graph.queries import get_paper

    db = ctx.obj["db"]
    p = get_paper(db, paper_id)
    if not p:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)

    known = [("doi", p.get("doi")), ("arxiv", p.get("arxiv_id")), ("s2", p.get("s2_id"))]
    known = [(id_type, value) for id_type, value in known if value]
    if not known:
        click.echo(f"Paper #{paper_id} has no S2 ID, arXiv ID, or DOI to look up.", err=True)
        raise SystemExit(1)

    found = None
    for id_type, value in known:
        try:
            found = asyncio.run(fetch_metadata(id_type, value, S2_API_KEY))
        except Exception as e:  # noqa: BLE001 - any failure means try the next source
            click.echo(f"Lookup of {value} failed: {e}", err=True)
        if found:
            break
    if not found:
        click.echo(f"Could not find metadata for paper #{paper_id}.", err=True)
        raise SystemExit(1)

    db.execute(
        "UPDATE papers SET s2_id=COALESCE(NULLIF(?, ''), s2_id), "
        "arxiv_id=COALESCE(NULLIF(?, ''), arxiv_id), "
        "doi=COALESCE(NULLIF(?, ''), doi), "
        "title=COALESCE(NULLIF(?, ''), title), "
        "authors=COALESCE(NULLIF(?, '[]'), authors), abstract=COALESCE(NULLIF(?, ''), abstract), "
        "year=COALESCE(?, year) "
        "WHERE id=?",
        (
            found.get("s2_id", ""),
            found.get("arxiv_id", ""),
            found.get("doi", ""),
            found.get("title", ""),
            json.dumps(found.get("authors", [])),
            found.get("abstract", ""),
            found.get("year"),
            paper_id,
        ),
    )
    db.commit()
    click.echo(f"Updated paper #{paper_id}: {found.get('title', '')}")


@papers.command("related")
@click.argument("paper_id", type=int)
@click.option("--top-k", default=5, help="Number of related papers.")
@click.pass_context
def papers_related(ctx, paper_id, top_k):
    """Find papers similar to the given paper via embedding similarity."""
    from .graph.queries import get_paper
    from .ingest.embed import find_related

    db = ctx.obj["db"]
    p = get_paper(db, paper_id)
    if not p:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)

    results = find_related(paper_id, CHROMA_PATH, EMBEDDING_MODEL, top_k=top_k)
    if not results:
        click.echo("No related papers found.")
        return

    click.echo(f"Papers related to #{paper_id}: {p['title'][:60]}\n")
    for i, r in enumerate(results, 1):
        click.echo(f"  {i}. [{r['paper_id']}] {r['title'][:60]} (score: {r['score']:.3f})")


@cli.command()
@click.option("--port", default=MCP_PORT, help="Server port.")
@click.option("--host", default="127.0.0.1", help="Bind address (use 0.0.0.0 for Docker).")
@click.option(
    "--transport",
    type=click.Choice(["stdio", "streamable-http"]),
    default="stdio",
    help="MCP transport type.",
)
def serve(port, host, transport):
    """Start the MCP server for Claude integration."""
    from .mcp_server.server import create_app

    app = create_app()
    if transport == "streamable-http":
        click.echo(f"Starting MCP server on {host}:{port} (streamable-http)...")
        app.run(transport="streamable-http", host=host, port=port)
    else:
        app.run(transport="stdio")
