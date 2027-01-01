"""Hybrid tier logic, offline: a stand-in browser plus a local fake Google over plain HTTP.

Checks what the HTTP requests carry (browser-copied headers in order, same-origin click semantics, cookies),
that /goto is resolved from its 302 without contacting the destination, and that a gate or a block sends work
back to the browser / rests the identity. The real-browser path is covered by test_camoufox_backend.py.
"""

from __future__ import annotations

import contextlib
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import FIXTURES, fixture_by_id
from gsearch_parse.models import SearchError, SearchRequest, SearchResponse

hybrid = pytest.importorskip("gsearch_core.hybrid")
from gsearch_core.client import SearchClient  # noqa: E402
from gsearch_core.fetch import FetchedPage  # noqa: E402
from gsearch_core.geo import Place  # noqa: E402

pytestmark = pytest.mark.anyio

BROWSER_HEADERS = {  # order and values as the browser's own document request
    "host": "x",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) Gecko/20100101 Firefox/152.0",
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "accept-language": "ar-TN,ar;q=0.9",
    "accept-encoding": "gzip, deflate, br, zstd",
    "referer": "https://www.google.com/",
    "alt-used": "www.google.com",
    "connection": "keep-alive",
    "cookie": "SHOULD_BE_REBUILT",
    "upgrade-insecure-requests": "1",
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "same-origin",
    "sec-fetch-user": "?1",
}


@dataclass
class Seen:
    requests: list[tuple[str, list[tuple[str, str]]]] = field(default_factory=list)
    destination_hits: int = 0


@pytest.fixture
def fake() -> Iterator[tuple[str, Seen]]:
    seen = Seen()
    serp = fixture_by_id("c3-paa").html()
    gate = (FIXTURES / "synthetic" / "js-gate.html").read_text(encoding="utf-8")
    wall = (FIXTURES / "synthetic" / "sign-in-wall.html").read_text(encoding="utf-8")
    loader = fixture_by_id("c10-loader-p4").html()

    class Google(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.requests.append((self.path, list(self.headers.items())))
            parts = urlsplit(self.path)
            params = parse_qs(parts.query)
            q = params.get("q", [""])[0]
            if parts.path == "/goto":
                blob = parse_qs(parts.query)["url"][0]
                self.send_response(302)
                self.send_header("Location", f"https://destination.example/{blob}")
                self.end_headers()
                return
            if parts.path == "/search" and q == "gate me":
                body, status = gate, 200
            elif parts.path == "/search" and q == "block me":
                self.send_response(302)
                self.send_header("Location", "/sorry/index?continue=/search")
                self.end_headers()
                return
            elif parts.path == "/search" and q == "slow down":
                body, status = "<html><body>Too many requests</body></html>", 429
            elif parts.path == "/sorry/index":
                body, status = "<html>IP address: 203.0.113.9</html>", 429
            elif int(params.get("start", ["0"])[0]) >= 30:  # page 4 and up: a wall, except for the loader
                body, status = (loader if params.get("asearch") == ["arc"] else wall), 200
                if q == "nothing deeper":
                    body = ')]}\'\n33;["EIFIXTURE0","2609",null,[3,0,1,1,0]]'
            elif q == "long page":  # like live Google: script and image data after the results
                body, status = (
                    serp.replace("</body>", '<div id="xjs"></div>' + "x" * 3_000_000 + "</body>"),
                    200,
                )
            else:
                body, status = serp, 200
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Set-Cookie", "NID=rotated; Path=/")
            self.end_headers()
            data = body.encode("utf-8")
            with contextlib.suppress(OSError):  # the client stops reading after the results
                for i in range(0, len(data), 65536):
                    self.wfile.write(data[i : i + 65536])
                    self.wfile.flush()

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Google)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", seen
    server.shutdown()


@dataclass
class FakeConfig:
    base_url: str
    proxy_url: str | None = None
    evidence_dir: Path = field(default_factory=lambda: Path(tempfile.mkdtemp(prefix="gsearch-evidence-")))
    place: Any = None


class FakeBrowser:
    """Stands in for CamoufoxFetcher: same public surface, no real browser."""

    def __init__(self, base_url: str) -> None:
        self.config = FakeConfig(base_url)
        self.fetches = 0
        self.searches = 0
        self.resolves = 0
        self.blocks: list[str] = []
        self.parked = 0
        self.admitted: list[bool] = []
        self.pages: list[int] = []

    async def fetch(self, req: SearchRequest, *, admitted: bool = False) -> FetchedPage:
        self.fetches += 1
        self.admitted.append(admitted)
        self.pages.append(req.page)
        self.searches += 1
        return FetchedPage(
            url=f"{self.config.base_url}/search?q=x",
            status=200,
            html=fixture_by_id("c3-paa").html(),
            engine="gecko",
            backend="camoufox",
        )

    async def export_session(self) -> dict[str, Any]:
        cookies = [
            {"name": "AEC", "value": "a1"},
            {"name": "NID", "value": "n1"},
            {"name": "DV", "value": "d1"},
        ]
        return {"cookies": cookies, "headers": dict(BROWSER_HEADERS), "hl": "ar"}

    async def admit(self) -> None:
        return None

    def record_search(self) -> None:
        self.searches += 1

    def record_resolve(self) -> None:
        self.resolves += 1

    def record_block(self, reason: str) -> int:
        self.blocks.append(reason)
        return 3600

    def note_used(self) -> None:
        return None

    async def close_session(self) -> None:
        self.parked += 1

    def status(self) -> dict[str, Any]:
        return {"identity": "fake"}

    async def aclose(self) -> None:
        return None


def _names(headers: list[tuple[str, str]]) -> list[str]:
    return [k.lower() for k, _ in headers]


async def test_first_search_mints_in_browser_then_http_with_browser_headers(fake: tuple[str, Seen]) -> None:
    base, seen = fake
    browser = FakeBrowser(base)
    fetcher = hybrid.HybridFetcher(browser)
    client = SearchClient(fetcher)
    try:
        first = await client.search(SearchRequest(query="what is asyncio in python", resolve_links=True))
        assert isinstance(first, SearchResponse) and first.meta.backend == "camoufox"
        assert browser.fetches == 1

        second = await client.search(SearchRequest(query="python asyncio tutorial"))
        assert isinstance(second, SearchResponse), second
        assert second.meta.backend == "hybrid-http"
        assert browser.fetches == 1  # no browser involved in the second search
        assert browser.parked == 1  # browser closed once its session was adopted

        search_reqs = [(p, h) for p, h in seen.requests if p.startswith("/search")]
        path, headers = search_reqs[-1]
        assert "hl=ar" in path  # the browser session's language carries over
        got = dict((k.lower(), v) for k, v in headers)
        trail = [(p[:30], dict((k.lower(), v) for k, v in h).get("cookie")) for p, h in seen.requests]
        assert "cookie" in got, trail
        assert got["user-agent"] == BROWSER_HEADERS["user-agent"]
        assert got["accept-language"] == "ar-TN,ar;q=0.9"
        assert got["sec-fetch-site"] == "same-origin" and got["sec-fetch-user"] == "?1"
        assert got["referer"] == "https://www.google.com/"
        assert got["cookie"].startswith("AEC=a1; NID=")
        assert "alt-used" not in got and "SHOULD_BE_REBUILT" not in got["cookie"]
        order = [n for n in _names(headers) if n in BROWSER_HEADERS]
        expected = [
            "host",
            "user-agent",
            "accept",
            "accept-language",
            "accept-encoding",
            "referer",
            "cookie",
            "upgrade-insecure-requests",
            "sec-fetch-dest",
            "sec-fetch-mode",
            "sec-fetch-site",
            "sec-fetch-user",
        ]
        assert [n for n in order if n != "connection"] == expected
    finally:
        await fetcher.aclose()


async def test_cookies_rotate_from_set_cookie(fake: tuple[str, Seen]) -> None:
    base, seen = fake
    fetcher = hybrid.HybridFetcher(FakeBrowser(base))
    client = SearchClient(fetcher)
    try:
        await client.search(SearchRequest(query="one"))
        await client.search(SearchRequest(query="two"))  # HTTP: server rotates NID
        await client.search(SearchRequest(query="three"))  # must send the rotated value
        trail = [(path[:30], dict((k.lower(), v) for k, v in h).get("cookie")) for path, h in seen.requests]
        _, headers = [r for r in seen.requests if r[0].startswith("/search")][-1]
        assert "NID=rotated" in dict((k.lower(), v) for k, v in headers).get("cookie", ""), trail
    finally:
        await fetcher.aclose()


async def test_result_urls_resolved_over_http_from_302(fake: tuple[str, Seen]) -> None:
    base, seen = fake
    browser = FakeBrowser(base)
    fetcher = hybrid.HybridFetcher(browser)
    client = SearchClient(fetcher)
    try:
        resp = await client.search(SearchRequest(query="what is asyncio in python", resolve_links=True))
        assert isinstance(resp, SearchResponse)
        assert all(str(r.url).startswith("https://destination.example/FIXTURE_") for r in resp.organic)
        assert browser.resolves == len(resp.organic) + sum(len(b.links) for b in resp.answer_boxes)
        assert all(x.url is not None for b in resp.answer_boxes for x in b.links)
        assert seen.destination_hits == 0  # Location was read, never followed

        await client.search(
            SearchRequest(query="python asyncio tutorial", resolve_links=True)
        )  # links after HTTP
        gotos = [dict((k.lower(), v) for k, v in h) for p, h in seen.requests if p.startswith("/goto")]
        assert gotos and all("cookie" not in h for h in gotos)  # links never carry the session
    finally:
        await fetcher.aclose()


async def test_a_block_over_http_keeps_the_page_and_the_session_exit_ip(
    fake: tuple[str, Seen], tmp_path: Path
) -> None:
    base, _ = fake
    browser = FakeBrowser(base)
    browser.config.evidence_dir = tmp_path
    browser.config.place = Place(ip="198.51.100.7", country="GB", timezone="Europe/London", locale="en-GB")
    fetcher = hybrid.HybridFetcher(browser)
    client = SearchClient(fetcher)
    try:
        await client.search(SearchRequest(query="first"))
        resp = await client.search(SearchRequest(query="block me"))
        assert isinstance(resp, SearchError) and resp.evidence_ref is not None
        folder = Path(resp.evidence_ref)
        assert "IP address: 203.0.113.9" in (folder / "page.html").read_text(encoding="utf-8")
        assert "session exit ip: 198.51.100.7" in (folder / "url.txt").read_text(encoding="utf-8")
    finally:
        await fetcher.aclose()


async def test_gate_over_http_remints_in_browser(fake: tuple[str, Seen]) -> None:
    base, _ = fake
    browser = FakeBrowser(base)
    fetcher = hybrid.HybridFetcher(browser)
    client = SearchClient(fetcher)
    try:
        await client.search(SearchRequest(query="first"))
        resp = await client.search(SearchRequest(query="gate me"))
        assert isinstance(resp, SearchResponse)  # served by the browser fallback
        assert browser.fetches == 2
        assert fetcher.stats["remints"] == 1
        assert browser.admitted == [False, True]  # the redone search does not take a second token
        assert browser.searches == 2  # nor counts twice against the daily cap
    finally:
        await fetcher.aclose()


async def test_a_page_past_the_sign_in_wall_comes_from_the_loader(fake: tuple[str, Seen]) -> None:
    base, seen = fake
    browser = FakeBrowser(base)
    fetcher = hybrid.HybridFetcher(browser)
    client = SearchClient(fetcher)
    try:
        resp = await client.search(SearchRequest(query="roman empire", page=5, time_range="y"))
        assert isinstance(resp, SearchResponse), resp
        assert resp.meta.backend == "hybrid-http" and len(resp.organic) == 9
        assert browser.pages == [1]  # a cold session opens on page 1, never on the walled page

        path, headers = seen.requests[-1]
        params = {k: v[0] for k, v in parse_qs(urlsplit(path).query).items()}
        ei = params["ei"]
        assert ei and params["start"] == "40" and params["tbs"] == "qdr:y" and params["hl"] == "ar"
        assert (
            params["async"].startswith(f"arc_id:srp_{ei}_140,")
            and f"_id:arc-srp_{ei}_140," in params["async"]
        )
        got = {k.lower(): v for k, v in headers}
        assert (got["accept"], got["sec-fetch-dest"], got["sec-fetch-mode"]) == ("*/*", "empty", "cors")
        assert got["cookie"].startswith("AEC=a1") and not {
            "sec-fetch-user",
            "upgrade-insecure-requests",
        } & set(got)

        assert isinstance(await client.search(SearchRequest(query="other", page=4)), SearchResponse)
        assert browser.fetches == 1  # a warm session needs no page 1 of the new query
        await client.search(SearchRequest(query="other", page=3))
        assert "asearch" not in seen.requests[-1][0]  # pages 1 to 3 are asked for as before
    finally:
        await fetcher.aclose()


async def test_an_empty_loader_reply_is_an_error_and_the_next_search_reopens(fake: tuple[str, Seen]) -> None:
    browser = FakeBrowser(fake[0])
    fetcher = hybrid.HybridFetcher(browser)
    client = SearchClient(fetcher)
    try:
        resp = await client.search(SearchRequest(query="nothing deeper", page=4))
        assert isinstance(resp, SearchError) and resp.code == "sign_in_wall" and not resp.retryable
        assert fetcher.status()["http_session"] is False and browser.blocks == []
    finally:
        await fetcher.aclose()


async def test_a_slow_down_over_http_is_a_block_without_rest(fake: tuple[str, Seen], tmp_path: Path) -> None:
    base, _ = fake
    browser = FakeBrowser(base)
    browser.config.evidence_dir = tmp_path
    fetcher = hybrid.HybridFetcher(browser)
    try:
        await fetcher.fetch(SearchRequest(query="first"))
        page = await fetcher.fetch(SearchRequest(query="slow down"))
        assert page.block_retry_after_s == 900  # the pool tries another exit
        assert browser.blocks == [] and fetcher.status()["http_session"] is False
    finally:
        await fetcher.aclose()


def test_evidence_keeps_only_the_newest_folders(tmp_path: Path) -> None:
    from gsearch_core.camoufox_backend import EVIDENCE_KEEP, evidence_folder

    for i in range(EVIDENCE_KEEP + 5):
        evidence_folder(tmp_path, f"20261101T{i:06d}-captcha")
    names = sorted(p.name for p in tmp_path.iterdir())
    assert len(names) == EVIDENCE_KEEP and names[0] == "20261101T000005-captcha"


async def test_the_mcp_server_starts_on_the_home_ip_backend(fake: tuple[str, Seen]) -> None:
    from gsearch_mcp.server import build_server
    from mcp import Client

    fetcher = hybrid.HybridFetcher(FakeBrowser(fake[0]))  # what fetcher_from_env gives without a proxy
    async with Client(build_server(SearchClient(fetcher), live=True)) as client:
        assert "google_search" in {t.name for t in (await client.list_tools()).tools}


async def test_block_over_http_rests_identity_and_drops_session(fake: tuple[str, Seen]) -> None:
    base, _ = fake
    browser = FakeBrowser(base)
    fetcher = hybrid.HybridFetcher(browser)
    client = SearchClient(fetcher)
    try:
        await client.search(SearchRequest(query="first"))
        resp = await client.search(SearchRequest(query="block me"))
        assert isinstance(resp, SearchError) and resp.code == "captcha"
        assert resp.retry_after_s == 3600
        assert browser.blocks == ["captcha (http)"]
        assert fetcher.status()["http_session"] is False
    finally:
        await fetcher.aclose()


async def test_an_http_search_stops_reading_after_the_results(fake: tuple[str, Seen]) -> None:
    base, _ = fake
    fetcher = hybrid.HybridFetcher(FakeBrowser(base))
    client = SearchClient(fetcher)
    try:
        await client.search(SearchRequest(query="what is asyncio in python"))  # opens the session
        resp = await client.search(SearchRequest(query="long page"))
        assert isinstance(resp, SearchResponse) and resp.meta.backend == "hybrid-http"
        assert len(resp.organic) == 8
        assert fetcher.stats["http_bytes"] < 1_000_000  # not the 3 MB that follow the results
    finally:
        await fetcher.aclose()
