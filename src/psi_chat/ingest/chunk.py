"""Text chunking with paragraph, sentence, and character-level fallbacks."""

from __future__ import annotations

import re


def chunk_text(
    text: str, chunk_size: int = 1000, overlap: int = 200, min_chunk: int = 50
) -> list[str]:
    """Split text into overlapping chunks, preferring paragraph then sentence boundaries."""
    paragraphs = re.split(r"\n\s*\n", text)
    paragraphs = [p.strip() for p in paragraphs if p.strip()]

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
