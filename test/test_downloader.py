"""Tests for arXiv, Semantic Scholar, and Unpaywall download backends."""

from pathlib import Path

import httpx
import pytest
import respx

from psi_chat.downloader.arxiv import (
    normalize_arxiv_id,
    strip_version,
    fetch_arxiv_metadata,
    download_arxiv_pdf,
)
from psi_chat.downloader.semantic_scholar import fetch_s2_paper, search_s2_by_title, _parse_paper
from psi_chat.downloader.unpaywall import find_open_access_pdf
from psi_chat.downloader.resolve import _parse_identifier, _validate_identifier


ARXIV_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2301.00774v1</id>
    <title>Test Paper Title</title>
    <summary>This is the abstract.</summary>
    <published>2023-01-02T00:00:00Z</published>
    <author><name>Alice Smith</name></author>
    <author><name>Bob Jones</name></author>
    <arxiv:doi>10.1234/test</arxiv:doi>
  </entry>
</feed>"""

S2_PAPER_RESPONSE = {
    "paperId": "abc123",
    "externalIds": {"ArXiv": "2301.00774", "DOI": "10.1234/test"},
    "title": "Test Paper",
    "authors": [{"name": "Alice"}, {"name": "Bob"}],
    "abstract": "An abstract.",
    "year": 2023,
    "citationCount": 10,
    "referenceCount": 20,
}

UNPAYWALL_RESPONSE = {
    "best_oa_location": {
        "url_for_pdf": "https://example.com/paper.pdf",
        "url": "https://example.com/paper",
    }
}


def test_normalize_arxiv_id():
    assert normalize_arxiv_id("arxiv:2301.00774") == "2301.00774"
    assert normalize_arxiv_id("arXiv:2301.00774") == "2301.00774"
    assert normalize_arxiv_id("2301.00774") == "2301.00774"


def test_strip_version():
    assert strip_version("2301.00774v2") == "2301.00774"
    assert strip_version("2301.00774") == "2301.00774"


def test_parse_identifier():
    assert _parse_identifier("arxiv:2301.00774") == ("arxiv", "2301.00774")
    assert _parse_identifier("doi:10.1234/test") == ("doi", "10.1234/test")
    assert _parse_identifier("s2:abc123") == ("s2", "abc123")
    assert _parse_identifier("10.1234/test") == ("doi", "10.1234/test")
    assert _parse_identifier("2301.00774") == ("arxiv", "2301.00774")


@respx.mock
@pytest.mark.asyncio
async def test_fetch_arxiv_metadata():
    import psi_chat.downloader.arxiv as arx
    arx._last_request_time = 0

    respx.get("https://export.arxiv.org/api/query").mock(
        return_value=httpx.Response(200, text=ARXIV_RESPONSE)
    )
    result = await fetch_arxiv_metadata("2301.00774")
    assert result["title"] == "Test Paper Title"
    assert result["arxiv_id"] == "2301.00774"
    assert len(result["authors"]) == 2
    assert result["year"] == 2023


@respx.mock
@pytest.mark.asyncio
async def test_download_arxiv_pdf(tmp_path):
    import psi_chat.downloader.arxiv as arx
    arx._last_request_time = 0

    respx.get("https://arxiv.org/pdf/2301.00774").mock(
        return_value=httpx.Response(200, content=b"%PDF-fake-content")
    )
    path = await download_arxiv_pdf("2301.00774", tmp_path)
    assert path.exists()
    assert path.name == "2301.00774.pdf"


def test_parse_s2_paper():
    result = _parse_paper(S2_PAPER_RESPONSE)
    assert result["s2_id"] == "abc123"
    assert result["arxiv_id"] == "2301.00774"
    assert result["title"] == "Test Paper"
    assert len(result["authors"]) == 2


@respx.mock
@pytest.mark.asyncio
async def test_fetch_s2_paper():
    import psi_chat.downloader.semantic_scholar as s2
    s2._semaphore = None

    respx.get("https://api.semanticscholar.org/graph/v1/paper/arxiv:2301.00774").mock(
        return_value=httpx.Response(200, json=S2_PAPER_RESPONSE)
    )
    result = await fetch_s2_paper("arxiv:2301.00774")
    assert result is not None
    assert result["s2_id"] == "abc123"


@respx.mock
@pytest.mark.asyncio
async def test_fetch_s2_paper_not_found():
    import psi_chat.downloader.semantic_scholar as s2
    s2._semaphore = None

    respx.get("https://api.semanticscholar.org/graph/v1/paper/arxiv:9999.99999").mock(
        return_value=httpx.Response(404)
    )
    result = await fetch_s2_paper("arxiv:9999.99999")
    assert result is None


@respx.mock
@pytest.mark.asyncio
async def test_find_open_access_pdf():
    respx.get("https://api.unpaywall.org/v2/10.1234/test").mock(
        return_value=httpx.Response(200, json=UNPAYWALL_RESPONSE)
    )
    url = await find_open_access_pdf("10.1234/test", "test@example.com")
    assert url == "https://example.com/paper.pdf"


@pytest.mark.asyncio
async def test_find_open_access_no_email():
    result = await find_open_access_pdf("10.1234/test", "")
    assert result is None


def test_validate_identifier_valid_arxiv():
    _validate_identifier("arxiv", "2301.00774")
    _validate_identifier("arxiv", "2301.00774v2")


def test_validate_identifier_valid_doi():
    _validate_identifier("doi", "10.1234/test.paper")


def test_validate_identifier_valid_s2():
    _validate_identifier("s2", "abc123def456")


def test_validate_identifier_rejects_null_bytes():
    with pytest.raises(ValueError, match="null bytes"):
        _validate_identifier("arxiv", "2301.00774\x00")


def test_validate_identifier_rejects_control_chars():
    with pytest.raises(ValueError, match="control characters"):
        _validate_identifier("doi", "10.1234/\n")


def test_validate_identifier_rejects_too_long():
    with pytest.raises(ValueError, match="too long"):
        _validate_identifier("arxiv", "x" * 300)


def test_validate_identifier_rejects_bad_arxiv():
    with pytest.raises(ValueError, match="Invalid arXiv"):
        _validate_identifier("arxiv", "../../etc/passwd")


def test_validate_identifier_rejects_bad_doi():
    with pytest.raises(ValueError, match="Invalid DOI"):
        _validate_identifier("doi", "not-a-doi")


def test_validate_identifier_rejects_bad_s2():
    with pytest.raises(ValueError, match="Invalid Semantic Scholar"):
        _validate_identifier("s2", "not/valid!!")


@respx.mock
@pytest.mark.asyncio
async def test_download_arxiv_pdf_size_limit(tmp_path):
    import psi_chat.downloader.arxiv as arx
    from psi_chat.downloader.arxiv import download_arxiv_pdf

    arx._last_request_time = 0

    oversized = b"X" * 1_000_001
    respx.get("https://arxiv.org/pdf/2301.00774").mock(
        return_value=httpx.Response(200, content=oversized)
    )

    import psi_chat.downloader.arxiv as arxiv_mod
    original = arxiv_mod.MAX_PDF_BYTES
    arxiv_mod.MAX_PDF_BYTES = 1_000_000
    try:
        with pytest.raises(ValueError, match="limit"):
            await download_arxiv_pdf("2301.00774", tmp_path)
    finally:
        arxiv_mod.MAX_PDF_BYTES = original


S2_SEARCH_RESPONSE = {"data": [S2_PAPER_RESPONSE], "total": 1}


@respx.mock
@pytest.mark.asyncio
async def test_search_s2_by_title():
    import psi_chat.downloader.semantic_scholar as s2
    s2._semaphore = None

    respx.get("https://api.semanticscholar.org/graph/v1/paper/search").mock(
        return_value=httpx.Response(200, json=S2_SEARCH_RESPONSE)
    )
    result = await search_s2_by_title("Test Paper")
    assert result is not None
    assert result["s2_id"] == "abc123"
    assert result["title"] == "Test Paper"


@respx.mock
@pytest.mark.asyncio
async def test_search_s2_by_title_no_results():
    import psi_chat.downloader.semantic_scholar as s2
    s2._semaphore = None

    respx.get("https://api.semanticscholar.org/graph/v1/paper/search").mock(
        return_value=httpx.Response(200, json={"data": [], "total": 0})
    )
    result = await search_s2_by_title("Nonexistent Paper Title XYZ")
    assert result is None
