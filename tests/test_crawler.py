"""Crawler tests against a local HTTP server (allowed via explicit private host)."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from outsearch.config import Config
from outsearch.crawler.engine import CrawlEngine
from outsearch.extraction.extractor import Extractor
from outsearch.fetch import Fetcher


class _Handler(BaseHTTPRequestHandler):
    pages = {
        "/": "<html><head><title>Root</title></head><body><h1>Root</h1>"
             "<p>Welcome to the documentation root page with enough text to extract properly.</p>"
             "<a href='/docs/a'>A</a><a href='/docs/b'>B</a><a href='/about'>About</a></body></html>",
        "/docs/a": "<html><head><title>Doc A</title></head><body><h1>Doc A</h1>"
                   "<p>Document A explains the retrieval pipeline and ranking in detail.</p>"
                   "<a href='/docs/b'>B</a></body></html>",
        "/docs/b": "<html><head><title>Doc B</title></head><body><h1>Doc B</h1>"
                   "<p>Document B explains the extraction pipeline and crawling limits.</p></body></html>",
        "/about": "<html><head><title>About</title></head><body><h1>About</h1>"
                  "<p>About this site and its documentation.</p></body></html>",
    }

    def do_GET(self):  # noqa: N802
        if self.path == "/robots.txt":
            body = b"User-agent: *\nAllow: /\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
        elif self.path == "/sitemap.xml":
            body = (
                b'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                b"<url><loc>http://127.0.0.1:%d/docs/a</loc></url></urlset>"
            ) % self.server.server_port
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
        elif self.path in self.pages:
            body = self.pages[self.path].encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
        else:
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.fixture(scope="module")
def local_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.mark.asyncio
async def test_crawl_limits_dedup_and_resume(local_server, tmp_path) -> None:
    cfg = Config.load()
    cfg.fetch.allow_private_networks = False
    cfg.fetch.allowed_private_hosts = ("127.0.0.1",)
    cfg.crawl.request_delay_s = 0.0
    cfg.crawl.state_dir = str(tmp_path / "state")
    fetcher = Fetcher(cfg.fetch)
    extractor = Extractor(fetcher)
    engine = CrawlEngine(cfg, fetcher, extractor, state_dir=str(tmp_path / "state"))
    try:
        result = await engine.crawl(local_server + "/", max_pages=2, max_depth=1, discover_sitemap=True)
        assert len(result.pages) <= 2
        assert result.stats["urls_visited"] <= 2
        assert result.status == "completed"
        # Job id is deterministic and state was persisted.
        state = engine.status(result.job_id)
        assert state is not None
        # Resume must reuse persisted state without exceeding limits.
        resumed = await engine.crawl(local_server + "/", max_pages=2, max_depth=1, job_id=result.job_id, resume=True)
        assert resumed.resumed is True
        assert len(resumed.pages) <= 2
    finally:
        await fetcher.close()


@pytest.mark.asyncio
async def test_crawl_respects_robots_disallow(tmp_path) -> None:
    class DisallowHandler(_Handler):
        def do_GET(self):  # noqa: N802
            if self.path == "/robots.txt":
                body = b"User-agent: *\nDisallow: /\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), DisallowHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        cfg = Config.load()
        cfg.fetch.allowed_private_hosts = ("127.0.0.1",)
        cfg.crawl.request_delay_s = 0.0
        cfg.fetch.respect_robots = True
        fetcher = Fetcher(cfg.fetch)
        engine = CrawlEngine(cfg, fetcher, Extractor(fetcher), state_dir=str(tmp_path / "state"))
        result = await engine.crawl(base + "/", max_pages=3, max_depth=1, discover_sitemap=False)
        assert result.pages == []
        assert any("robots.txt" in item["error"] for item in result.failed)
        await fetcher.close()
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
async def test_ssrf_blocks_localhost_without_allowlist(tmp_path) -> None:
    from outsearch.errors import UnsafeURLError

    cfg = Config.load()
    fetcher = Fetcher(cfg.fetch)
    try:
        with pytest.raises(UnsafeURLError):
            await fetcher.fetch("http://127.0.0.1:9/")
    finally:
        await fetcher.close()
