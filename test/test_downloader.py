"""Tests for arXiv, Crossref, Semantic Scholar, and Unpaywall backends."""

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
from psi_chat.downloader.crossref import (
    _parse_work,
    fetch_crossref_work,
    search_crossref_by_title,
)
from psi_chat.downloader.metadata import fetch_metadata
from psi_chat.downloader.semantic_scholar import fetch_s2_paper, search_s2_by_title, _parse_paper
from psi_chat.downloader.unpaywall import find_open_access_pdf
from psi_chat.downloader.resolve import (
    _parse_identifier,
    _validate_identifier,
    resolve_and_download,
)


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


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    """Skip rate-limit and backoff sleeps. Returns the delays asked for."""
    delays = []

    async def sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr("asyncio.sleep", sleep)
    return delays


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
    respx.get("https://api.semanticscholar.org/graph/v1/paper/arxiv:2301.00774").mock(
        return_value=httpx.Response(200, json=S2_PAPER_RESPONSE)
    )
    result = await fetch_s2_paper("arxiv:2301.00774")
    assert result is not None
    assert result["s2_id"] == "abc123"


@respx.mock
@pytest.mark.asyncio
async def test_fetch_s2_paper_not_found():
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
    respx.get("https://api.semanticscholar.org/graph/v1/paper/search").mock(
        return_value=httpx.Response(200, json={"data": [], "total": 0})
    )
    result = await search_s2_by_title("Nonexistent Paper Title XYZ")
    assert result is None


ARXIV_URL = "https://export.arxiv.org/api/query"
CROSSREF_URL = "https://api.crossref.org/works"
S2_URL = "https://api.semanticscholar.org/graph/v1/paper"
EMPTY_FEED = '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'

CROSSREF_WORK = {
    "DOI": "10.1234/test",
    "title": ["Principles for a direct <scp>SCF</scp> approach &amp;amp; more"],
    "subtitle": ["A Review"],
    "author": [
        {"given": "K.", "family": "Faegri", "suffix": "Jr."},
        {"name": "Some Collaboration"},
    ],
    "abstract": "<jats:title>Abstract</jats:title><jats:p>One.</jats:p><jats:p>Two.</jats:p>",
    "issued": {"date-parts": [[1982, 9]]},
}


def test_parse_crossref_work():
    work = _parse_work(CROSSREF_WORK)
    assert work["main_title"] == "Principles for a direct SCF approach & more"
    assert work["title"] == "Principles for a direct SCF approach & more: A Review"
    assert work["authors"] == ["K. Faegri", "Some Collaboration"]
    assert work["abstract"] == "One. Two."
    assert work["year"] == 1982


def test_parse_crossref_work_with_gaps():
    work = _parse_work(
        {"title": ["A Book"], "editor": [{"family": "Ed"}], "issued": {"date-parts": [[None]]}}
    )
    assert (work["authors"], work["year"], work["abstract"]) == (["Ed"], None, "")
    assert _parse_work({"DOI": "10.1234/untitled", "title": []}) is None


@respx.mock
@pytest.mark.asyncio
async def test_crossref_doi_is_escaped_in_the_url():
    route = respx.get(url__startswith=CROSSREF_URL).mock(
        return_value=httpx.Response(200, json={"message": CROSSREF_WORK})
    )
    assert await fetch_crossref_work("10.1234/a#b?c")
    assert route.calls[0].request.url.raw_path == b"/works/10.1234%2Fa%23b%3Fc"


@respx.mock
@pytest.mark.asyncio
async def test_crossref_search_skips_untitled_works():
    respx.get(CROSSREF_URL).mock(
        return_value=httpx.Response(
            200, json={"message": {"items": [{"DOI": "10.1/x"}, CROSSREF_WORK]}}
        )
    )
    assert [w["doi"] for w in await search_crossref_by_title("direct SCF")] == ["10.1234/test"]


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("api_key", ["", "key"])
async def test_s2_backs_off_then_gives_up(no_waiting, api_key):
    route = respx.get(f"{S2_URL}/abc").mock(return_value=httpx.Response(429))
    with pytest.raises(httpx.HTTPStatusError):
        await fetch_s2_paper("abc", api_key=api_key)
    assert route.call_count == 5
    assert [d for d in no_waiting if d in (2, 4, 8, 16, 32)] == [2, 4, 8, 16]


@pytest.mark.asyncio
async def test_rate_limiter_spaces_requests(no_waiting):
    from psi_chat.downloader.http_utils import RateLimiter

    limiter = RateLimiter(1.0)
    for _ in range(3):
        await limiter.wait()
    assert no_waiting == pytest.approx([1.0, 2.0], abs=0.1)  # the clock is not advanced


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("doi", ["10.48550/arXiv.2301.00774", None])
async def test_metadata_from_arxiv_does_not_ask_s2(doi):
    respx.get(ARXIV_URL).mock(return_value=httpx.Response(200, text=ARXIV_RESPONSE))
    found = await (fetch_metadata("doi", doi) if doi else fetch_metadata("arxiv", "2301.00774"))
    assert (found["provider"], found["arxiv_id"]) == ("arXiv", "2301.00774")


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "primary", [httpx.Response(200, text=EMPTY_FEED), httpx.Response(500)]
)
async def test_metadata_falls_back_to_s2(primary):
    respx.get(ARXIV_URL).mock(return_value=primary)
    respx.get(f"{S2_URL}/arxiv:2301.00774").mock(
        return_value=httpx.Response(200, json=S2_PAPER_RESPONSE)
    )
    assert (await fetch_metadata("arxiv", "2301.00774v2"))["provider"] == "Semantic Scholar"


@respx.mock
@pytest.mark.asyncio
async def test_metadata_not_found_differs_from_failure():
    crossref = respx.get(url__startswith=CROSSREF_URL).mock(return_value=httpx.Response(404))
    respx.get(url__startswith=S2_URL).mock(return_value=httpx.Response(404))
    assert await fetch_metadata("doi", "10.1234/test") is None
    crossref.mock(return_value=httpx.Response(500))
    with pytest.raises(httpx.HTTPStatusError):
        await fetch_metadata("doi", "10.1234/test")


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("s2_status", [200, 404])
async def test_add_by_doi_finds_the_arxiv_pdf_through_s2(tmp_path, s2_status):
    respx.get(url__startswith=CROSSREF_URL).mock(
        return_value=httpx.Response(200, json={"message": CROSSREF_WORK})
    )
    respx.get(url__startswith=S2_URL).mock(
        return_value=httpx.Response(s2_status, json=S2_PAPER_RESPONSE)
    )
    respx.get("https://arxiv.org/pdf/2301.00774").mock(
        return_value=httpx.Response(200, content=b"%PDF")
    )
    found = await resolve_and_download("doi:10.1234/test", tmp_path)
    assert found["year"] == 1982  # still Crossref's metadata
    assert bool(found["pdf_path"]) == (s2_status == 200)
