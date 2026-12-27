"""Author-year keys for papers, and the library file names built from them."""

from __future__ import annotations

import re
import unicodedata

from .ingest.identify import is_supplement

MAX_TITLE_SLUG = 60

# Letters that Unicode does not decompose into a base letter plus an accent.
_FOLD = str.maketrans({"ø": "o", "ł": "l", "đ": "d", "ð": "d", "ß": "ss", "æ": "ae", "œ": "oe"})


def ascii_fold(text: str) -> str:
    """Lowercase text and strip accents. Characters with no plain form are kept."""
    text = unicodedata.normalize("NFKD", text).lower().translate(_FOLD)
    return "".join(c for c in text if not unicodedata.combining(c))


def cite_key(paper: dict) -> str:
    """First author's last name + year, e.g. "almlof1982"."""
    authors = paper.get("authors") or []
    if isinstance(authors, str):
        authors = [authors]
    parts = authors[0].split() if authors else []
    last_name = re.sub(r"[^a-z]", "", ascii_fold(parts[-1])) if parts else ""
    return f"{last_name or 'unknown'}{paper.get('year') or 'nd'}"


def _title_slug(title: str) -> str:
    """Title as lowercase words joined by hyphens, cut at a word boundary."""
    text = re.sub(r"['\u2019]", "", ascii_fold(title))
    words = re.findall(r"[a-z0-9]+", text)
    slug = words[0][:MAX_TITLE_SLUG] if words else ""
    for word in words[1:]:
        if len(slug) + 1 + len(word) > MAX_TITLE_SLUG:
            break
        slug += f"-{word}"
    # A title ending in "Si" must not look like a supplement's "-si".
    while "-" in slug and is_supplement("", slug.rpartition("-")[2]):
        slug = slug.rpartition("-")[0]
    return slug


def library_stem(paper: dict, current_stem: str) -> str | None:
    """Standard file name (without .pdf) for a paper, or None if metadata is missing.

    Gives "almlof1982-principles-for-a-direct-scf-approach", plus "-si" for supplements.
    A name that is already standard, including a "-2" added for a clash, is returned as is.
    """
    key = cite_key(paper)
    slug = _title_slug(paper.get("title") or "")
    if key.startswith("unknown") or not paper.get("year") or not slug:
        return None
    stem = f"{key}-{slug}"
    if re.fullmatch(re.escape(stem) + r"(-si)?(-\d+)?", current_stem):
        return current_stem
    return f"{stem}-si" if is_supplement(paper["title"], current_stem) else stem
