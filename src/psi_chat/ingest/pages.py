"""Find the PDF page each passage came from, by matching its words with the pages' text.

Extracted text does not record page breaks, and MinerU's has different line breaks and
equations from the PDF's own. Matching handles both, and lets a library ingested before
page numbers existed gain them without extracting or embedding anything again.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

_HYPHEN_BREAK = re.compile(r"(?<=\w)[-\u00ad\u2010]\s*\n\s*(?=\w)")
_WORD = re.compile(r"[^\W_]+")
_MATH = re.compile(r"\$\$.*?\$\$|\$[^$\n]+\$", re.DOTALL)
_TAG = re.compile(r"<[^<>]+>")
_SHINGLE = 3
# A page needs this share of the passage's word triples. With fewer, it would be a guess.
_MIN_SHARE = 0.2
_MIN_MATCHES = 3


def _shingles(text: str) -> list[tuple[str, ...]]:
    """Return the text's overlapping word triples, ignoring case, layout and hyphenation."""
    text = unicodedata.normalize("NFKC", _HYPHEN_BREAK.sub("", text)).lower()
    words = _WORD.findall(text)
    return [tuple(words[i : i + _SHINGLE]) for i in range(len(words) - _SHINGLE + 1)]


def locate_chunks(chunks: list[str], pages: list[str]) -> list[int | None]:
    """Return the 1-based page holding most of each chunk, or None where it is unclear.

    Chunks must be in document order. One with too few matching words, such as an equation
    on its own, takes the page of its neighbours if they agree.
    """
    if not pages:
        return [None] * len(chunks)
    where: dict[tuple[str, ...], set[int]] = defaultdict(set)
    for number, page in enumerate(pages, 1):
        for shingle in _shingles(page):
            where[shingle].add(number)

    needed: list[float] = []  # matches a page must have
    matches: list[dict[int, int]] = []
    votes: list[dict[int, float]] = []
    for chunk in chunks:
        shingles = _shingles(_TAG.sub(" ", _MATH.sub(" ", chunk)))
        count: dict[int, int] = defaultdict(int)
        vote: dict[int, float] = defaultdict(float)
        for shingle in shingles:
            found = where.get(shingle, ())
            for number in found:
                count[number] += 1
                vote[number] += 1 / len(found) / len(shingles)  # words on every page say little
        needed.append(max(_MIN_MATCHES, _MIN_SHARE * len(shingles)))
        matches.append(count)
        votes.append(vote)

    return _fill_gaps([
        page if _is_clear(matches[i], page, needed[i]) else None
        for i, page in enumerate(_best_path(votes, len(pages)))
    ])


def _is_clear(matches: dict[int, int], page: int, needed: float) -> bool:
    """True if a page has enough matches, and at most one other page has as many.

    Two pages can match equally when one repeats the other. More than that is a pattern,
    such as similar formulas on every page, which says nothing about where a chunk is from.
    """
    count = matches.get(page, 0)
    return count >= needed and sum(n >= count for n in matches.values()) <= 2


def _best_path(votes: list[dict[int, float]], n_pages: int) -> list[int]:
    """Choose a page per chunk, never going backwards, with the most votes in total.

    This settles passages that look alike, such as long lists of similar formulas.
    """
    # best[p]: the most votes so far with the current chunk on page p or earlier.
    # last[i][p]: the page chunk i then has.
    best = [0.0] * (n_pages + 1)
    last: list[list[int]] = []
    for vote in votes:
        row = [0] * (n_pages + 1)
        new = [0.0] * (n_pages + 1)
        top, top_page = -1.0, 1
        for page in range(1, n_pages + 1):
            score = best[page] + vote.get(page, 0.0)
            if score > top:
                top, top_page = score, page
            new[page], row[page] = top, top_page
        best = new
        last.append(row)

    path = []
    page = n_pages
    for row in reversed(last):
        page = row[page]
        path.append(page)
    return path[::-1]


def _fill_gaps(located: list[int | None]) -> list[int | None]:
    """Give each run of unplaced chunks its neighbours' page, if both sides have the same."""
    filled = list(located)
    previous = None
    for i, page in enumerate(located):
        if page is not None:
            previous = page
            continue
        following = next((p for p in located[i + 1 :] if p is not None), None)
        if previous is not None and previous == following:
            filled[i] = previous
    return filled
