"""Click CLI entry point for psi-chat."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import click

from .config import (
    CHROMA_PATH,
    DATA_DIR,
    EMBEDDING_MODEL,
    MCP_PORT,
    PDF_DIR,
    S2_API_KEY,
    SQLITE_PATH,
    TEXT_DIR,
    UNPAYWALL_EMAIL,
    safe_filename,
)
from .graph.db import init_db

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
    ctx.obj["db"] = init_db(SQLITE_PATH)


class _SkipLink(Exception):
    """Internal sentinel: Semantic Scholar lookup disabled via --no-link."""


def _read_id_file(path: str) -> list[str]:
    """Read identifiers from a file, one per line. Skip blanks and # comments."""
    ids = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                ids.append(line)
    return ids


def _add_single(db, identifier, do_ingest, hydrate):
    """Add a single paper by identifier. Returns (paper_id, title) or raises."""
    from .downloader.resolve import resolve_and_download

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
        existing = db.execute("SELECT id FROM papers WHERE s2_id = ?", (metadata["s2_id"],)).fetchone()
    if not existing and metadata.get("arxiv_id"):
        existing = db.execute("SELECT id FROM papers WHERE arxiv_id = ?", (metadata["arxiv_id"],)).fetchone()

    if existing:
        paper_id = existing["id"]
        db.execute(
            "UPDATE papers SET title=?, authors=?, abstract=?, year=?, doi=?, "
            "s2_id=?, pdf_path=COALESCE(?, pdf_path), source=? WHERE id=?",
            (
                metadata.get("title"),
                authors_json,
                metadata.get("abstract"),
                metadata.get("year"),
                metadata.get("doi"),
                s2_id,
                pdf_path,
                metadata.get("source"),
                paper_id,
            ),
        )
        db.commit()
        click.echo(f"Updated paper #{paper_id}: {metadata['title']}")
    else:
        cursor = db.execute(
            "INSERT INTO papers (s2_id, arxiv_id, doi, title, authors, abstract, year, pdf_path, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                s2_id,
                metadata.get("arxiv_id"),
                metadata.get("doi"),
                metadata.get("title"),
                authors_json,
                metadata.get("abstract"),
                metadata.get("year"),
                pdf_path,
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

    if hydrate:
        from .graph.citations import hydrate_citations

        stats = asyncio.run(hydrate_citations(db, paper_id, s2_api_key=S2_API_KEY))
        click.echo(
            f"  Citations: {stats['citations_added']} citing, "
            f"{stats['references_added']} references, "
            f"{stats['papers_discovered']} new papers"
        )


@cli.command()
@click.argument("identifier", required=False)
@click.option("--from-file", "id_file", type=click.Path(exists=True), help="File with one identifier per line.")
@click.option("--ingest/--no-ingest", default=True, help="Auto-ingest after download.")
@click.option("--hydrate/--no-hydrate", default=False, help="Auto-hydrate citations.")
@click.pass_context
def add(ctx, identifier, id_file, ingest, hydrate):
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
            _add_single(db, ident, ingest, hydrate)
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
    help="Look up each paper on Semantic Scholar by title. Use --no-link for bulk "
    "imports without an S2_API_KEY (rate limits make it slow), then run "
    "'psi papers link-all' later.",
)
@click.pass_context
def import_local(ctx, path, ingest, link):
    """Import a local PDF or directory of PDFs.

    Auto-links to Semantic Scholar by title when possible. A companion .txt
    file alongside the PDF overrides text extraction.
    """
    import shutil

    from .ingest.extract import extract_title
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

    for pdf in pdfs:
        escaped_name = pdf.name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        existing = db.execute(
            "SELECT id FROM papers WHERE pdf_path LIKE ? ESCAPE '\\'",
            (f"%{escaped_name}",),
        ).fetchone()
        if existing:
            click.echo(f"  Skipping {pdf.name} (already imported as #{existing['id']})")
            continue

        try:
            title = extract_title(pdf)
        except Exception:
            log.debug("Title extraction failed for %s", pdf.name, exc_info=True)
            title = ""
        if not title:
            title = pdf.stem.replace("_", " ").replace("-", " ")

        dest = PDF_DIR / safe_filename(pdf.name)
        PDF_DIR.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            shutil.copy2(str(pdf), str(dest))

        rel_pdf = str(dest.relative_to(DATA_DIR))
        cursor = db.execute(
            "INSERT INTO papers (title, pdf_path, source) VALUES (?, ?, 'local')",
            (title, rel_pdf),
        )
        db.commit()
        paper_id = cursor.lastrowid
        click.echo(f"Imported #{paper_id}: {title[:70]}")

        s2_meta = None
        try:
            if not link:
                raise _SkipLink
            from .downloader.semantic_scholar import search_s2_by_title

            s2_match = asyncio.run(search_s2_by_title(title, api_key=S2_API_KEY))
            if s2_match and s2_match.get("s2_id"):
                s2_meta = s2_match
                db.execute(
                    "UPDATE papers SET s2_id=?, "
                    "arxiv_id=COALESCE(NULLIF(?, ''), arxiv_id), "
                    "doi=COALESCE(NULLIF(?, ''), doi), "
                    "authors=?, abstract=?, "
                    "year=COALESCE(?, year) "
                    "WHERE id=?",
                    (
                        s2_match["s2_id"],
                        s2_match.get("arxiv_id", ""),
                        s2_match.get("doi", ""),
                        json.dumps(s2_match.get("authors", [])),
                        s2_match.get("abstract", ""),
                        s2_match.get("year"),
                        paper_id,
                    ),
                )
                db.commit()
                click.echo(f"  Linked to S2: {s2_match['s2_id']}")
        except _SkipLink:
            pass
        except Exception as e:
            log.debug("S2 auto-lookup failed for '%s': %s", title, e)

        companion_txt = pdf.with_suffix(".txt")
        if companion_txt.exists():
            TEXT_DIR.mkdir(parents=True, exist_ok=True)
            txt_dest = TEXT_DIR / f"{paper_id}.txt"
            shutil.copy2(str(companion_txt), str(txt_dest))
            click.echo(f"  Using companion text: {companion_txt.name}")

        if ingest:
            metadata = {"title": title, "arxiv_id": "", "doi": "", "year": None}
            if s2_meta:
                metadata.update({
                    "arxiv_id": s2_meta.get("arxiv_id", ""),
                    "doi": s2_meta.get("doi", ""),
                    "year": s2_meta.get("year"),
                })
            result = _ingest_paper(paper_id, dest, TEXT_DIR, CHROMA_PATH, metadata, EMBEDDING_MODEL, db_conn=db)
            db.execute("UPDATE papers SET text_path=?, ingested=1 WHERE id=?", (result["text_path"], paper_id))
            db.commit()
            click.echo(f"  Ingested: {result['num_chunks']} chunks")

    click.echo("Done.")


@cli.group()
def ingest():
    """Ingest pipeline commands."""
    pass


@ingest.command("paper")
@click.argument("paper_id", type=int)
@click.option("--force", is_flag=True, help="Re-extract and re-embed even if already ingested.")
@click.pass_context
def ingest_paper_cmd(ctx, paper_id, force):
    """Ingest a specific paper by ID."""
    from .ingest.pipeline import ingest_paper as _ingest_paper

    db = ctx.obj["db"]
    row = db.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if not row:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)
    if not row["pdf_path"]:
        click.echo(f"Paper #{paper_id} has no PDF.", err=True)
        raise SystemExit(1)

    if force:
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

        db.execute("DELETE FROM papers_fts WHERE rowid = ?", (paper_id,))
        db.execute("UPDATE papers SET ingested=0 WHERE id=?", (paper_id,))
        db.commit()
        click.echo(f"Cleared existing data for paper #{paper_id}")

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


@cli.command()
@click.argument("query")
@click.option("--top-k", default=5, help="Number of results.")
@click.option("--paper-id", type=int, default=None, help="Restrict to a specific paper.")
@click.option("--mode", type=click.Choice(["semantic", "keyword"]), default="semantic", help="Search mode.")
@click.pass_context
def search(ctx, query, top_k, paper_id, mode):
    """Search papers by semantic similarity or keyword match."""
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

    from .ingest.embed import search as _search

    where = {"paper_id": paper_id} if paper_id else None
    results = _search(query, CHROMA_PATH, EMBEDDING_MODEL, top_k=top_k, where=where)

    if not results:
        click.echo("No results found.")
        return

    for i, r in enumerate(results, 1):
        meta = r.get("metadata", {})
        score = r.get("score")
        score_str = f" ({score:.3f})" if score is not None else ""
        click.echo(f"\n--- Result {i}{score_str} ---")
        click.echo(f"Paper: {meta.get('title', 'Unknown')} (ID: {meta.get('paper_id', '?')})")
        click.echo(r["text"][:300])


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

    db.execute("DELETE FROM citations WHERE citing_paper_id = ? OR cited_paper_id = ?", (paper_id, paper_id))
    db.execute("DELETE FROM papers WHERE id = ?", (paper_id,))
    db.commit()
    click.echo(f"Removed paper #{paper_id}: {p['title']}")


@papers.command("link")
@click.argument("paper_id", type=int)
@click.argument("identifier")
@click.option("--hydrate/--no-hydrate", default=False, help="Auto-hydrate citations after linking.")
@click.pass_context
def papers_link(ctx, paper_id, identifier, hydrate):
    """Link a paper to an external identifier (arxiv:ID, doi:DOI, s2:ID)."""
    from .downloader.resolve import _parse_identifier, _validate_identifier
    from .downloader.semantic_scholar import fetch_s2_paper
    from .graph.queries import get_paper

    db = ctx.obj["db"]
    p = get_paper(db, paper_id)
    if not p:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)

    id_type, id_value = _parse_identifier(identifier)
    _validate_identifier(id_type, id_value)

    if id_type == "arxiv":
        s2_key = f"arxiv:{id_value}"
    elif id_type == "doi":
        s2_key = f"DOI:{id_value}"
    else:
        s2_key = id_value

    s2_data = asyncio.run(fetch_s2_paper(s2_key, api_key=S2_API_KEY))
    if not s2_data:
        click.echo(f"Could not find paper on Semantic Scholar: {identifier}", err=True)
        raise SystemExit(1)

    db.execute(
        "UPDATE papers SET s2_id=?, "
        "arxiv_id=COALESCE(NULLIF(?, ''), arxiv_id), "
        "doi=COALESCE(NULLIF(?, ''), doi), "
        "authors=?, abstract=?, title=COALESCE(NULLIF(?, ''), title), "
        "year=COALESCE(?, year) "
        "WHERE id=?",
        (
            s2_data["s2_id"],
            s2_data.get("arxiv_id", ""),
            s2_data.get("doi", ""),
            json.dumps(s2_data.get("authors", [])),
            s2_data.get("abstract", ""),
            s2_data.get("title", ""),
            s2_data.get("year"),
            paper_id,
        ),
    )
    db.commit()
    click.echo(f"Linked paper #{paper_id} to S2: {s2_data['s2_id']}")
    click.echo(f"  Title:  {s2_data.get('title', '')}")
    click.echo(f"  arXiv:  {s2_data.get('arxiv_id') or 'N/A'}")
    click.echo(f"  DOI:    {s2_data.get('doi') or 'N/A'}")

    if hydrate:
        from .graph.citations import hydrate_citations

        stats = asyncio.run(hydrate_citations(db, paper_id, s2_api_key=S2_API_KEY))
        click.echo(
            f"  Citations: {stats['citations_added']} citing, "
            f"{stats['references_added']} references, "
            f"{stats['papers_discovered']} new papers"
        )


@papers.command("link-all")
@click.option("--hydrate/--no-hydrate", default=False, help="Auto-hydrate citations for each linked paper.")
@click.pass_context
def papers_link_all(ctx, hydrate):
    """Link all papers without an S2 ID by searching Semantic Scholar by title."""
    from .downloader.semantic_scholar import search_s2_by_title

    db = ctx.obj["db"]
    rows = db.execute(
        "SELECT id, title FROM papers WHERE s2_id IS NULL OR s2_id = ''"
    ).fetchall()

    if not rows:
        click.echo("All papers already have S2 IDs.")
        return

    import time

    click.echo(f"Searching S2 for {len(rows)} unlinked papers...")
    linked = 0
    for i, row in enumerate(rows):
        if i > 0 and not S2_API_KEY:
            time.sleep(3)
        try:
            match = asyncio.run(search_s2_by_title(row["title"], api_key=S2_API_KEY))
        except Exception as e:
            click.echo(f"  #{row['id']}: S2 lookup failed ({e})")
            time.sleep(10)
            continue

        if not match or not match.get("s2_id"):
            click.echo(f"  #{row['id']}: no match — {row['title'][:60]}")
            continue

        db.execute(
            "UPDATE papers SET s2_id=?, "
            "arxiv_id=COALESCE(NULLIF(?, ''), arxiv_id), "
            "doi=COALESCE(NULLIF(?, ''), doi), "
            "authors=?, abstract=?, "
            "year=COALESCE(?, year) "
            "WHERE id=?",
            (
                match["s2_id"],
                match.get("arxiv_id", ""),
                match.get("doi", ""),
                json.dumps(match.get("authors", [])),
                match.get("abstract", ""),
                match.get("year"),
                row["id"],
            ),
        )
        db.commit()
        linked += 1
        click.echo(f"  #{row['id']}: linked — {match.get('title', '')[:60]}")

        if hydrate:
            from .graph.citations import hydrate_citations

            stats = asyncio.run(hydrate_citations(db, row["id"], s2_api_key=S2_API_KEY))
            click.echo(
                f"    {stats['citations_added']} citing, "
                f"{stats['references_added']} references, "
                f"{stats['papers_discovered']} new papers"
            )

    click.echo(f"Done. Linked {linked}/{len(rows)} papers.")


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
    """Re-fetch metadata from Semantic Scholar for a paper."""
    from .downloader.semantic_scholar import fetch_s2_paper
    from .graph.queries import get_paper

    db = ctx.obj["db"]
    p = get_paper(db, paper_id)
    if not p:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)

    s2_key = None
    if p.get("s2_id"):
        s2_key = p["s2_id"]
    elif p.get("arxiv_id"):
        s2_key = f"arxiv:{p['arxiv_id']}"
    elif p.get("doi"):
        s2_key = f"DOI:{p['doi']}"

    if not s2_key:
        click.echo(f"Paper #{paper_id} has no S2 ID, arXiv ID, or DOI to look up.", err=True)
        raise SystemExit(1)

    s2_data = asyncio.run(fetch_s2_paper(s2_key, api_key=S2_API_KEY))
    if not s2_data:
        click.echo(f"Could not find paper on Semantic Scholar: {s2_key}", err=True)
        raise SystemExit(1)

    db.execute(
        "UPDATE papers SET s2_id=COALESCE(NULLIF(?, ''), s2_id), "
        "arxiv_id=COALESCE(NULLIF(?, ''), arxiv_id), "
        "doi=COALESCE(NULLIF(?, ''), doi), "
        "title=COALESCE(NULLIF(?, ''), title), "
        "authors=?, abstract=COALESCE(NULLIF(?, ''), abstract), "
        "year=COALESCE(?, year) "
        "WHERE id=?",
        (
            s2_data.get("s2_id", ""),
            s2_data.get("arxiv_id", ""),
            s2_data.get("doi", ""),
            s2_data.get("title", ""),
            json.dumps(s2_data.get("authors", [])),
            s2_data.get("abstract", ""),
            s2_data.get("year"),
            paper_id,
        ),
    )
    db.commit()
    click.echo(f"Updated paper #{paper_id}: {s2_data.get('title', '')}")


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


@cli.group()
def citations():
    """Citation graph commands."""
    pass


@citations.command("hydrate")
@click.argument("paper_id", type=int)
@click.option("--depth", default=1, help="Recursion depth for citation traversal.")
@click.pass_context
def citations_hydrate(ctx, paper_id, depth):
    """Fetch citations for a paper from Semantic Scholar."""
    from .graph.citations import hydrate_citations

    db = ctx.obj["db"]
    stats = asyncio.run(hydrate_citations(db, paper_id, s2_api_key=S2_API_KEY, depth=depth))
    click.echo(
        f"Citations: {stats['citations_added']} citing, "
        f"{stats['references_added']} references, "
        f"{stats['papers_discovered']} new papers discovered"
    )


@citations.command("hydrate-all")
@click.pass_context
def citations_hydrate_all(ctx):
    """Fetch citations from Semantic Scholar for all papers that have an S2 ID but no citation edges."""
    from .graph.citations import hydrate_all_pending

    db = ctx.obj["db"]
    stats = asyncio.run(hydrate_all_pending(db, s2_api_key=S2_API_KEY))
    click.echo(
        f"Done. {stats['citations_added']} citing, "
        f"{stats['references_added']} references, "
        f"{stats['papers_discovered']} new papers discovered"
    )


@citations.command("show")
@click.argument("paper_id", type=int)
@click.pass_context
def citations_show(ctx, paper_id):
    """Show citations and references for a paper."""
    from .graph.queries import get_citations, get_paper, get_references

    db = ctx.obj["db"]
    p = get_paper(db, paper_id)
    if not p:
        click.echo(f"Paper #{paper_id} not found.", err=True)
        raise SystemExit(1)

    click.echo(f"Paper: {p['title']}\n")

    citing = get_citations(db, paper_id)
    click.echo(f"Cited by ({len(citing)}):")
    for c in citing:
        click.echo(f"  [{c['id']}] {c['title']} ({c.get('year', '?')})")

    refs = get_references(db, paper_id)
    click.echo(f"\nReferences ({len(refs)}):")
    for r in refs:
        click.echo(f"  [{r['id']}] {r['title']} ({r.get('year', '?')})")


@citations.command("common")
@click.argument("id_a", type=int)
@click.argument("id_b", type=int)
@click.pass_context
def citations_common(ctx, id_a, id_b):
    """Find papers cited by both paper A and paper B."""
    from .graph.queries import get_common_references

    db = ctx.obj["db"]
    common = get_common_references(db, id_a, id_b)
    if not common:
        click.echo("No common references found.")
        return

    click.echo(f"Common references ({len(common)}):")
    for p in common:
        click.echo(f"  [{p['id']}] {p['title']} ({p.get('year', '?')})")


@citations.command("export")
@click.option("--format", "fmt", type=click.Choice(["dot"]), default="dot", help="Export format.")
@click.option("--paper-id", type=int, default=None, help="Center on a paper.")
@click.option("--depth", default=1, help="Traversal depth from center paper.")
@click.pass_context
def citations_export(ctx, fmt, paper_id, depth):
    """Export the citation graph as DOT (Graphviz) format."""
    from .export import to_dot
    from .graph.queries import get_all_citation_edges, get_citation_graph

    db = ctx.obj["db"]

    if paper_id is not None:
        graph = get_citation_graph(db, paper_id, depth=depth)
        if not graph["center"]:
            click.echo(f"Paper #{paper_id} not found.", err=True)
            raise SystemExit(1)
        nodes = graph["nodes"]
        edges = graph["edges"]
    else:
        data = get_all_citation_edges(db)
        nodes = data["nodes"]
        edges = data["edges"]

    if not edges:
        click.echo("No citation edges to export.")
        return

    click.echo(to_dot(nodes, edges), nl=False)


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
