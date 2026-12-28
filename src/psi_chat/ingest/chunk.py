"""Text chunking with paragraph, sentence, and character-level fallbacks."""

from __future__ import annotations

import re

# What bibliography entries are made of: author initials, years, journal abbreviations or
# links, and entry numbers such as "[12] Smith", "(12) Smith", "12. Smith, J." or "12J. Smith".
_INITIAL = re.compile(r"(?<![^\W\d_])[A-Z]\.(?=[\s,;~-]|[A-Z]\.)")
_YEAR = re.compile(r"\b(?:1[89]\d\d|20[0-4]\d)[a-z]?\b")
_SOURCE = re.compile(
    r"\b(?:J|Chem|Phys|Rev|Lett|Comput|Acta|Int|Soc|Am|Mol|Proc|Theor|Mater|Sci|Adv|Commun"
    r"|Appl|Math|Trans|Ann|Nat|Natl|Acad|Angew|Eds?|[Vv]ol|pp|et al)\.|doi|arXiv|https?:"
)
_ENTRY = re.compile(
    r"(?:\[\d{1,3}\]|\(\d{1,3}\))\s+[A-Z]"
    r"|(?<!\S)\d{1,3}(?:\.\s+[A-Z][\w'’-]+,\s[A-Z]\.|(?:[A-Z]\.[ -]?)+\s?[A-Z][a-z])"
)

_TABLE_CAPTION = re.compile(r"table\s+[A-Z]?\.?\d", re.IGNORECASE)


def is_reference_list(text: str) -> bool:
    """True if a chunk is mostly bibliography entries.

    Judged by content, since many PDFs have no "References" heading to go by and some have
    an appendix after it. Page footers name a journal and year too, so those alone are not
    enough.
    """
    per_100 = 100 / max(len(text), 200)
    if len(_YEAR.findall(text)) * per_100 < 0.35:
        return False
    if len(_ENTRY.findall(text)) >= 2:
        return True
    initials = len(_INITIAL.findall(text)) * per_100
    return initials >= 1.5 and initials + len(_SOURCE.findall(text)) * per_100 >= 2


def _is_table(para: str) -> bool:
    """True for an HTML table or a Markdown pipe table."""
    return para.startswith("<table") or all(
        line.lstrip().startswith("|") for line in para.splitlines()
    )


def _is_atomic(para: str) -> bool:
    """True for a table, with or without its caption, or a display equation."""
    return para.startswith("$$") or _is_table(para) or _is_table(para.partition("\n\n")[2] or "-")


def _join_captions(paragraphs: list[str]) -> list[str]:
    """Attach each table to the caption above it, so a search for one finds both."""
    joined: list[str] = []
    for para in paragraphs:
        if joined and _is_table(para) and _TABLE_CAPTION.match(joined[-1]):
            joined[-1] += "\n\n" + para
        else:
            joined.append(para)
    return joined


def chunk_text(
    text: str, chunk_size: int = 1000, overlap: int = 200, min_chunk: int = 50
) -> list[str]:
    """Split text into overlapping chunks, preferring paragraph then sentence boundaries.

    Tables and display equations are never split, so a chunk holding one can be longer
    than chunk_size.
    """
    paragraphs = re.split(r"\n\s*\n", text)
    paragraphs = _join_captions([p.strip() for p in paragraphs if p.strip()])

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for para in paragraphs:
        if current_len + len(para) > chunk_size and current:
            chunk = "\n\n".join(current)
            if len(chunk) >= min_chunk:
                chunks.append(chunk)

            overlap_parts: list[str] = []
            overlap_len = 0
            for p in reversed(current):
                if overlap_len + len(p) > overlap:
                    break
                overlap_parts.insert(0, p)
                overlap_len += len(p)
            current = overlap_parts
            current_len = overlap_len

        if len(para) > chunk_size:
            if current:
                chunk = "\n\n".join(current)
                if len(chunk) >= min_chunk:
                    chunks.append(chunk)
                current = []
                current_len = 0

            if _is_atomic(para):
                chunks.append(para)
                continue

            sentences = re.split(r"(?<=[.!?])\s+", para)
            if len(sentences) <= 1:
                for start in range(0, len(para), chunk_size - overlap):
                    piece = para[start : start + chunk_size]
                    if len(piece) >= min_chunk:
                        chunks.append(piece)
            else:
                sent_buf: list[str] = []
                sent_len = 0
                for sent in sentences:
                    if sent_len + len(sent) > chunk_size and sent_buf:
                        chunk = " ".join(sent_buf)
                        if len(chunk) >= min_chunk:
                            chunks.append(chunk)
                        overlap_sents: list[str] = []
                        olen = 0
                        for s in reversed(sent_buf):
                            if olen + len(s) > overlap:
                                break
                            overlap_sents.insert(0, s)
                            olen += len(s)
                        sent_buf = overlap_sents
                        sent_len = olen
                    sent_buf.append(sent)
                    sent_len += len(sent)
                if sent_buf:
                    chunk = " ".join(sent_buf)
                    if len(chunk) >= min_chunk:
                        chunks.append(chunk)
        else:
            current.append(para)
            current_len += len(para)

    if current:
        chunk = "\n\n".join(current)
        if len(chunk) >= min_chunk:
            chunks.append(chunk)

    return chunks
