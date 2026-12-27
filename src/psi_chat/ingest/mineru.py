"""PDF-to-Markdown conversion with MinerU, for papers whose equations pymupdf cannot read.

MinerU is a separate program, not a dependency of psi-chat. The "convert" service in
compose.yml has it; the default image does not. On the host it can be installed by hand.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

TIERS = ("basic", "standard", "advanced")

INSTALL_HINT = (
    "mineru-kit not found. Install it with: uv tool install 'mineru==4.5.6' "
    "(or set PSI_MINERU_BIN to its path)."
)

_MATH = re.compile(r"(\$\$.*?\$\$|\$[^$\n]+\$)", re.DOTALL)
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
# Groups whose spaces are part of what they print.
_TEXT_GROUP = re.compile(r"(\\(?:text\w*|mbox|operatorname)\s*\{[^{}]*\})")


class MinerUError(RuntimeError):
    """MinerU is missing, failed, or produced no text."""


def _tighten_math(math: str) -> str:
    """Drop spaces MinerU adds inside formulas: 'x _ { i }' -> 'x_{i}', '2. 4 3' -> '2.43'.

    They change nothing in the rendered formula, but make numbers impossible to search for.
    """
    parts = _TEXT_GROUP.split(math)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"(?<!\\)[ \t]+(?=[{}_^])", "", parts[i])
        parts[i] = re.sub(r"(?<=[{_^])[ \t]+", "", parts[i])
        parts[i] = re.sub(r"(?:(?<=\d)|(?<=\d\.))[ \t]+(?=\d)", "", parts[i])
    return "".join(parts)


def clean_markdown(markdown: str) -> str:
    """Prepare MinerU's Markdown for indexing.

    Embedded images become an "[image]" marker, so a reader can tell that something
    is missing. Bold marks are dropped because MinerU applies them to ordinary text.
    """
    text = _IMAGE.sub("[image]", markdown)
    text = re.sub(r"\[image\](?:\s*\[image\])+", "[image]", text)

    parts = _MATH.split(text)
    for i, part in enumerate(parts):
        parts[i] = _tighten_math(part) if i % 2 else part.replace("**", "")
    text = "".join(parts)

    text = re.sub(r"[ \t]+$", "", text, flags=re.MULTILINE)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def convert_pdf(pdf_path: Path, tier: str = "standard") -> str:
    """Convert a PDF to cleaned Markdown with LaTeX equations. Raises MinerUError."""
    binary = shutil.which(os.environ.get("PSI_MINERU_BIN") or "mineru-kit")
    if not binary:
        raise MinerUError(INSTALL_HINT)

    env = {"MINERU_TELEMETRY_DISABLED": "1", **os.environ}
    with tempfile.TemporaryDirectory(prefix="psi-mineru-") as tmp:
        out = Path(tmp) / "out.md"
        # Progress goes straight to the terminal: a book takes half an hour or more.
        proc = subprocess.run(
            [binary, "parse", str(pdf_path.resolve()), "-o", str(out), "--tier", tier],
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            raise MinerUError(f"MinerU failed on {pdf_path.name} (exit code {proc.returncode})")
        text = clean_markdown(out.read_text(encoding="utf-8")) if out.is_file() else ""

    if not text.replace("[image]", "").strip():
        raise MinerUError(f"MinerU found no text in {pdf_path.name}")
    return text
