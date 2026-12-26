"""PDF text extraction with OCR fallback, header/footer removal, and title detection."""

from __future__ import annotations

import logging
import re
from collections import Counter
from pathlib import Path

import pymupdf

log = logging.getLogger(__name__)

OCR_CHAR_THRESHOLD = 50


def _detect_repeating_lines(pages_text: list[str], threshold: float = 0.5) -> set[str]:
    """Identify lines appearing as first/last on many pages (headers/footers)."""
    if len(pages_text) < 4:
        return set()

    first_lines: list[str] = []
    last_lines: list[str] = []
    for text in pages_text:
        lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
        if len(lines) >= 2:
            first_lines.append(lines[0])
            last_lines.append(lines[-1])

    repeating = set()
    min_count = max(3, int(len(pages_text) * threshold))
    for line, count in Counter(first_lines).items():
        if count >= min_count and len(line) < 200:
            repeating.add(line)
    for line, count in Counter(last_lines).items():
        if count >= min_count and len(line) < 200:
            repeating.add(line)
    return repeating


def extract_text(pdf_path: Path) -> str:
    """Extract text from a PDF, with OCR fallback for low-yield pages."""
    doc = pymupdf.open(str(pdf_path))
    pages_text = []
    ocr_pages = 0
    for page in doc:
        text = page.get_text("text")
        if len(text.strip()) < OCR_CHAR_THRESHOLD:
            try:
                tp = page.get_textpage_ocr(flags=0, full=True)
                text = page.get_text("text", textpage=tp)
                ocr_pages += 1
            except Exception:
                pass
        pages_text.append(text)
    doc.close()

    if ocr_pages:
        log.info("OCR used on %d/%d pages of %s", ocr_pages, len(pages_text), pdf_path.name)

    repeating = _detect_repeating_lines(pages_text)

    cleaned = []
    for text in pages_text:
        lines = text.strip().splitlines()
        filtered = [l for l in lines if l.strip() not in repeating]
        cleaned.append("\n".join(filtered))

    total_chars = sum(len(t) for t in cleaned)
    if total_chars < 100 and len(pages_text) > 0:
        log.warning("Only %d chars extracted from %d pages of %s", total_chars, len(pages_text), pdf_path.name)

    return "\n\n".join(cleaned)


def extract_and_save(pdf_path: Path, text_dir: Path, paper_id: int) -> Path:
    """Extract text from a PDF and save to {text_dir}/{paper_id}.txt."""
    text_dir.mkdir(parents=True, exist_ok=True)
    dest = text_dir / f"{paper_id}.txt"
    text = extract_text(pdf_path)
    dest.write_text(text, encoding="utf-8")
    return dest


# Lines that are page furniture rather than a title: arXiv stamps, journal
# running heads, DOIs, copyright notices, volume/page numbers.
_TITLE_JUNK = [
    re.compile(r"^\s*arxiv[:\s]", re.I),
    re.compile(r"^\s*(doi|https?://|www\.|issn|isbn)\b", re.I),
    re.compile(r"^\s*(downloaded|licensed|copyright|\u00a9|\(c\)\s*\d{4})", re.I),
    re.compile(r"all rights reserved", re.I),
    re.compile(r"^\s*(vol\.?|volume|no\.?|issue|pp\.?|pages?)\s*\d", re.I),
    re.compile(r"\b(vol|volume)\.?\s*\d+\b.*\b(19|20)\d{2}\b", re.I),
    re.compile(r"^\s*(journal|proceedings|international journal|annals|letters|review)\b.{0,80}\d", re.I),
    # A masthead is the journal name alone: short, few words, no subtitle colon.
    re.compile(
        r"^\s*(the\s+)?(journal of|international journal of|proceedings of|annals of|"
        r"transactions on|acta|physical review|molecular physics|chemical physics|"
        r"computer physics communications|applied sciences|nature|science)"
        r"[^:]{0,40}$",
        re.I,
    ),
    re.compile(r"^\s*(preprint|submitted|accepted|received|revised|published|manuscript)\b", re.I),
    re.compile(r"^[\W\d\s]*$"),  # digits and punctuation only
]

# Metadata titles produced by authoring tools rather than by an author.
_META_JUNK = re.compile(
    r"^\s*(untitled|no job name|microsoft word|document\d*|paper\d*|manuscript|main|draft|"
    r"output|print|temp|\S+\.(doc|docx|pdf|tex|dvi|ps|indd))\b",
    re.I,
)


def _looks_like_junk(line: str) -> bool:
    return any(p.search(line) for p in _TITLE_JUNK)


def _clean_title(text: str) -> str:
    """Collapse whitespace and repair words hyphenated across line breaks."""
    text = re.sub(r"(\w)-\s*\n\s*(?=[a-z])", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text.strip(" .,;:-\u2013\u2014*\u2020\u2021")


def _plausible_title(text: str, stem: str = "") -> bool:
    """A title should be sentence-length, multi-word, and mostly letters."""
    if not (10 <= len(text) <= 300):
        return False
    if len(text.split()) < 2:
        return False
    letters = sum(c.isalpha() for c in text)
    if letters < len(text) * 0.5:
        return False
    if _looks_like_junk(text):
        return False
    if stem and text.strip().lower() == stem.strip().lower():
        return False
    return True


def _title_from_layout(doc) -> str:
    """Find the title as the largest-font text block in the upper part of page 1.

    Scientific papers set the title in the largest type on the first page, which
    is far more reliable than taking the first line of extracted text (that is
    usually a journal running head or an arXiv stamp).
    """
    page = doc[0]
    try:
        info = page.get_text("dict")
    except Exception:
        return ""

    page_height = page.rect.height or 1.0
    lines: list[tuple[float, float, float, str]] = []  # (size, top, bottom, text)
    for block in info.get("blocks", []):
        if block.get("type") != 0:  # image block
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = "".join(s.get("text", "") for s in spans).strip()
            if not text:
                continue
            size = max((s.get("size", 0.0) for s in spans), default=0.0)
            top, bottom = line["bbox"][1], line["bbox"][3]
            lines.append((round(size, 1), top, bottom, text))

    # Titles sit in the top half; section headings further down can be large too.
    candidates = [
        ln for ln in lines if ln[1] < page_height * 0.55 and not _looks_like_junk(ln[3])
    ]
    if not candidates:
        return ""

    max_size = max(ln[0] for ln in candidates)
    # Allow a small tolerance so mixed-size title lines stay together.
    title_lines = sorted(
        (ln for ln in candidates if ln[0] >= max_size - 0.4), key=lambda ln: ln[1]
    )
    if not title_lines:
        return ""

    # Keep only the first vertically contiguous run: a title wraps onto adjacent
    # lines, but an equally large heading lower down is a different element.
    group = [title_lines[0]]
    for prev, cur in zip(title_lines, title_lines[1:]):
        if cur[1] - prev[2] > max_size * 1.2:
            break
        group.append(cur)

    return _clean_title(" ".join(ln[3] for ln in group))


def extract_title(pdf_path: Path) -> str:
    """Best-effort title for a PDF, or "" if nothing plausible is found.

    Tries embedded PDF metadata, then the largest-font text on page 1, then the
    first line of page 1 that is not obvious page furniture.
    """
    stem = pdf_path.stem
    try:
        doc = pymupdf.open(str(pdf_path))
    except Exception:
        return ""

    try:
        if doc.page_count == 0:
            return ""

        meta_title = _clean_title((doc.metadata or {}).get("title") or "")
        if meta_title and not _META_JUNK.match(meta_title) and _plausible_title(meta_title, stem):
            return meta_title

        layout_title = _title_from_layout(doc)
        if _plausible_title(layout_title, stem):
            return layout_title

        for raw in doc[0].get_text("text").splitlines():
            line = _clean_title(raw)
            if _plausible_title(line, stem):
                return line

        return meta_title if _plausible_title(meta_title, stem) else ""
    finally:
        doc.close()
