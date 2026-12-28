"""Paper metadata from arXiv and Crossref, with Semantic Scholar as the fallback."""

from __future__ import annotations

import logging
import re

from .arxiv import fetch_arxiv_metadata, strip_version
from .crossref import fetch_crossref_work
from .semantic_scholar import fetch_s2_paper

log = logging.getLogger(__name__)

# DOIs that arXiv issues are registered with DataCite, so Crossref does not have them.
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(.+)$", re.IGNORECASE)


async def fetch_metadata(id_type: str, id_value: str, s2_api_key: str = "") -> dict | None:
    """Fetch metadata for an 'arxiv', 'doi' or 's2' identifier.

    Semantic Scholar is asked only if arXiv or Crossref fails or lacks the paper. Returns
    None if nobody has it, and raises if that could not be established.
    """
    if id_type == "doi" and (m := _ARXIV_DOI.match(id_value)):
        id_type, id_value = "arxiv", m.group(1)

    error = None
    if id_type == "s2":
        s2_key = id_value
    else:
        s2_key = f"DOI:{id_value}" if id_type == "doi" else f"arxiv:{strip_version(id_value)}"
        try:
            if id_type == "doi":
                result = await fetch_crossref_work(id_value)
            else:
                result = await fetch_arxiv_metadata(id_value)
            if result:
                return result
        except Exception as e:  # noqa: BLE001 - any failure means try the next source
            log.warning("Lookup of %s failed (%s), trying Semantic Scholar", id_value, e)
            error = e

    result = await fetch_s2_paper(s2_key, api_key=s2_api_key)
    if result is None and error:
        raise error
    return result
