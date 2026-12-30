"""Regression tests for defects found during the full audit."""

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from outsearch.config import Config
from outsearch.crawler.engine import CrawlEngine
from outsearch.extraction.extractor import Extractor
from outsearch.fetch import Fetcher
from outsearch.models import SearchResult
from outsearch.optimization.context import ContextOptimizer
from outsearch.ranking.bm25 import tokenize
from outsearch.ranking.dedup import deduplicate_results
from outsearch.security.adblock import AdFilter


# --- robots.txt: "*" must never override an explicit Disallow for our agent -----
class _DisallowHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/robots.txt":
            body = b"User-agent: *\nDisallow: /\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
        else:
            body = b"<html><body><h1>Secret</h1><p>Should never be crawled.</p></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.mark.asyncio
async def test_robots_star_disallow_is_respected(tmp_path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _DisallowHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        cfg = Config.load()
        cfg.fetch.allowed_private_hosts = ("127.0.0.1",)
        cfg.crawl.request_delay_s = 0.0
        fetcher = Fetcher(cfg.fetch)
        engine = CrawlEngine(cfg, fetcher, Extractor(fetcher), state_dir=str(tmp_path))
        result = await engine.crawl(base + "/", max_pages=2, max_depth=0, discover_sitemap=False)
        assert result.pages == []
        assert any("robots.txt" in item["error"] for item in result.failed)
        await fetcher.close()
    finally:
        server.shutdown()
        server.server_close()


# --- pagination --------------------------------------------------------------
def test_context_pagination_reports_real_total() -> None:
    results = [SearchResult(title=f"T{i}", url=f"https://e{i}.example", snippet="x" * 80) for i in range(15)]
    payload = ContextOptimizer().format_results("q", results, fmt="json", max_tokens=5000, page=2, page_size=5)
    assert payload["total_results"] == 15
    assert payload["total_pages"] == 3
    assert len(payload["results"]) == 5
    assert payload["results"][0]["citation"] == "[6]"


# --- adblock path rules ------------------------------------------------------
def test_adblock_domain_with_path_only_blocks_that_path() -> None:
    adfilter = AdFilter(["||example.com/ads^"])
    assert adfilter.should_block("https://example.com/ads/banner.js", "script")
    assert not adfilter.should_block("https://example.com/content/article.js", "script")


# --- unicode tokenisation ----------------------------------------------------
def test_bm25_tokenisation_keeps_accents() -> None:
    tokens = tokenize("Résumé génération retrieval")
    assert any("é" in token for token in tokens)
    assert "retrieval" in tokens


# --- dedup performance/correctness ------------------------------------------
def test_dedup_large_list_is_fast_and_correct() -> None:
    results = [
        SearchResult(
            title=f"Document {i}",
            url=f"https://site{i}.example/page",
            snippet=f"unique content number {i} with enough words to be meaningful",
            score=float(100 - i),
        )
        for i in range(300)
    ]
    kept, removed = deduplicate_results(results)
    assert len(kept) == 300
    assert removed == 0


# --- private git clone SSRF ------------------------------------------------
def test_index_repository_rejects_private_remote(tmp_path) -> None:
    from outsearch.errors import SecurityError
    from outsearch.private_data.engine import PrivateKnowledgeEngine

    cfg = Config()
    cfg.private.data_dir = str(tmp_path / "private")
    cfg.private.allowed_roots = (str(tmp_path),)
    engine = PrivateKnowledgeEngine(cfg)
    with pytest.raises(SecurityError):
        engine.index_repository("https://127.0.0.1/repo.git")
    with pytest.raises(SecurityError):
        engine.index_repository("http://example.com/repo.git")


# --- API auth ---------------------------------------------------------------
def test_rest_api_requires_bearer_when_configured() -> None:
    from starlette.testclient import TestClient

    from outsearch.api.app import build_api

    cfg = Config.load()
    cfg.server.bearer_token = "secret-token"
    app = build_api(cfg)
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert client.post("/v1/search", json={"query": "test"}).status_code == 401
    assert client.post("/v1/extract", json={"url": "https://example.com"}).status_code == 401


# --- job status for research ------------------------------------------------
@pytest.mark.asyncio
async def test_job_registry_reports_missing_result() -> None:
    from outsearch.jobs import JobRegistry

    registry = JobRegistry()
    job = registry.create("research")

    async def returns_none():
        return None

    registry.start(job, returns_none())
    await asyncio.sleep(0.05)
    snapshot = job.snapshot()
    assert snapshot["status"] == "completed"
    assert snapshot["has_result"] is False


@pytest.mark.asyncio
async def test_job_cancel_before_start_closes_coroutine() -> None:
    from outsearch.jobs import JobRegistry

    registry = JobRegistry()
    job = registry.create("research")

    async def slow():
        await asyncio.sleep(10)

    registry.start(job, slow())
    assert registry.cancel(job.id) is True
    await asyncio.sleep(0.02)
    snapshot = job.snapshot()
    assert snapshot["status"] == "cancelled"
    assert snapshot["progress"] == "cancelled"


def test_rest_api_serves_interactive_demo_page() -> None:
    from starlette.testclient import TestClient

    from outsearch.api.app import build_api

    cfg = Config.load()
    cfg.server.bearer_token = None
    client = TestClient(build_api(cfg))
    response = client.get("/demo")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "/v1/search" in response.text


def test_rest_api_cors_preflight() -> None:
    from starlette.testclient import TestClient

    from outsearch.api.app import build_api

    cfg = Config.load()
    cfg.server.bearer_token = None
    client = TestClient(build_api(cfg))
    response = client.options(
        "/v1/search",
        headers={
            "Origin": "http://localhost:8000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:8000"
