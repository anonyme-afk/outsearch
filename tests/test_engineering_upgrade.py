"""Tests for the engineering upgrade: profiles, breaker, disk cache, replay,
benchmark dataset, SearXNG rotation, plugins, doctor and Rust acceleration."""

from __future__ import annotations

import json
import time

import pytest

from outsearch.cache.disk import DiskCache
from outsearch.config import Config
from outsearch.intelligence.circuit import CircuitBreaker
from outsearch.models import SearchResult


# ---------------------------------------------------------------- profiles ---
def test_search_profiles_have_strict_budgets() -> None:
    cfg = Config.load()
    cfg.search.mode = "fast"
    fast = cfg.search.profile()
    assert fast.name == "fast" and fast.total_budget_s <= 2.5
    cfg.search.mode = "deep"
    deep = cfg.search.profile()
    assert deep.name == "deep" and deep.total_budget_s > fast.total_budget_s
    cfg.search.mode = "balanced"
    assert cfg.search.profile().name == "balanced"


# ------------------------------------------------------------ circuit --------
def test_circuit_breaker_opens_and_cools_down() -> None:
    breaker = CircuitBreaker(failure_threshold=3, cooldowns=(1, 5, 10))
    assert breaker.allow("ddg")
    for _ in range(3):
        breaker.record("ddg", ok=False, error="challenge")
    assert breaker.state("ddg") == "open"
    assert breaker.allow("ddg") is False
    # A success on another provider does not affect ddg.
    breaker.record("wiki", ok=True)
    assert breaker.state("wiki") == "closed"
    # After the cooldown, a single half-open probe is allowed.
    breaker._entries["ddg"].opened_until = time.monotonic() - 0.01
    assert breaker.allow("ddg") is True
    assert breaker.allow("ddg") is False  # only one probe in flight
    breaker.record("ddg", ok=True)
    assert breaker.state("ddg") == "closed"


def test_router_skips_open_circuit_providers() -> None:
    from outsearch.intelligence.router import AdaptiveSearchRouter
    from outsearch.providers.base import BaseProvider

    class Dummy(BaseProvider):
        name = "dummy"
        strengths = ("general",)

        async def _search(self, query, *, limit, freshness, domains):
            return []

    class Healthy(BaseProvider):
        name = "healthy"
        strengths = ("general",)

        async def _search(self, query, *, limit, freshness, domains):
            return []

    class Healthy2(Healthy):
        name = "healthy2"

    cfg = Config.load()
    providers = {
        "dummy": Dummy(cfg, None),
        "healthy": Healthy(cfg, None),
        "healthy2": Healthy2(cfg, None),
    }  # type: ignore[arg-type]
    router = AdaptiveSearchRouter(cfg, providers)
    for _ in range(cfg.search.breaker_failures):
        router.record("dummy", ok=False, latency_ms=10.0, error="challenge")
    plan = router.plan(query="q", intent="factual", freshness="any", suggested=["dummy", "healthy", "healthy2"])
    # The open provider is skipped while at least two healthy providers remain.
    assert "dummy" not in plan.providers and "healthy" in plan.providers and "healthy2" in plan.providers

    # If every circuit is open, the router degrades gracefully and retries free providers.
    for _ in range(cfg.search.breaker_failures):
        router.record("healthy", ok=False, latency_ms=10.0, error="challenge")
        router.record("healthy2", ok=False, latency_ms=10.0, error="challenge")
    plan_all_open = router.plan(query="q", intent="factual", freshness="any", suggested=["dummy", "healthy"])
    assert plan_all_open.providers, "degraded retry should not return an empty plan"


# --------------------------------------------------------------- disk cache ---
@pytest.mark.asyncio
async def test_disk_cache_roundtrip_and_stats(tmp_path) -> None:
    cache = DiskCache(tmp_path / "pages.sqlite3")
    await cache.set_page("https://example.com", {"title": "Example", "text": "hello"})
    entry = await cache.get_page("https://example.com")
    assert entry is not None and entry.page["title"] == "Example"
    await cache.set("k", {"a": 1}, ttl_s=60)
    assert await cache.get("k") == {"a": 1}
    stats = cache.stats_sync()
    assert stats["pages"] == 1 and stats["kv"] == 1
    assert cache.get_page_sync("https://missing.example") is None
    cache.close()


# --------------------------------------------------------------- replay ------
def test_replay_transport_roundtrip(tmp_path) -> None:
    from outsearch.benchmarks.replay import Recorder, ReplayTransport
    from outsearch.fetch import RawResponse

    path = tmp_path / "cassette.jsonl"
    recorder = Recorder(path)
    response = RawResponse(
        url="https://example.com", final_url="https://example.com", status=200,
        headers={"content-type": "text/html"}, body=b"<html><body>Hello</body></html>",
        content_type="text/html", elapsed_ms=5.0,
    )
    recorder.record("https://example.com", response)
    recorder.save()

    transport = ReplayTransport(path)
    assert len(transport) == 1
    replayed = transport.fetch("https://example.com")
    assert replayed.status == 200 and b"Hello" in replayed.body
    # Volatile query params are normalised away.
    assert transport.fetch("https://example.com?utm_source=x").status == 200
    from outsearch.benchmarks.replay import CassetteError

    with pytest.raises(CassetteError):
        transport.fetch("https://other.example/")


# --------------------------------------------------------------- generator ---
def test_benchmark_dataset_has_500_plus_stratified_queries() -> None:
    from collections import Counter

    from outsearch.benchmarks.generator import generate

    rows = generate(seed=42, target=520)
    assert len(rows) >= 500
    assert len({r["id"] for r in rows}) == len(rows)
    strata = Counter(r["stratum"] for r in rows)
    for required in ("factual_short", "multi_constraint", "multilingual", "ambiguous", "adversarial"):
        assert strata[required] > 0, required
    assert any(r["language"] == "fr" for r in rows)
    assert any(r["adversarial"] == "heavy_pdf" for r in rows)


def test_extraction_metrics() -> None:
    from outsearch.benchmarks.extraction_metrics import score_extraction, useful_text_ratio

    clean = "# Title\n\nThis is real prose about retrieval systems and ranking."
    noisy = "https://example.com/a " * 50 + clean
    assert useful_text_ratio(clean) > useful_text_ratio(noisy)
    score = score_extraction("https://e.example", clean, expected_terms=["retrieval"], max_chars=500)
    assert score.term_recall == 1.0 and score.truncated is False


# --------------------------------------------------------------- SearXNG -----
@pytest.mark.asyncio
async def test_searxng_multi_instance_rotation() -> None:
    from outsearch.providers.searxng import SearXNGProvider

    class FakeFetcher:
        def __init__(self):
            self.calls: list[str] = []

        async def fetch(self, url, **kwargs):
            self.calls.append(url)
            status = 403 if "bad" in url else 429 if "limited" in url else 200
            body = json.dumps({"results": [{"title": "MCP", "url": "https://modelcontextprotocol.io/x", "content": "Model Context Protocol specification", "engine": "bing"}]}) if status == 200 else ""

            class R:
                pass

            r = R()
            r.status, r.text, r.body, r.headers, r.content_type = status, body, body.encode(), {}, "application/json"
            return r

    cfg = Config.load()
    cfg.search.searx_url = None
    cfg.search.searx_urls = ("http://bad:8080", "http://limited:8080", "http://good:8080")
    fetcher = FakeFetcher()
    provider = SearXNGProvider(cfg, fetcher)  # type: ignore[arg-type]
    response = await provider.search("model context protocol", limit=5)
    assert response.error is None and response.results
    assert response.results[0].provider == "searxng"
    assert any("good" in c for c in fetcher.calls)


# --------------------------------------------------------------- plugins -----
def test_plugins_summary_and_require() -> None:
    from outsearch.plugins import require, summary

    info = summary()
    assert "browser" in info and "pdf" in info and "html" in info
    assert info["html"]["available"] is True
    assert require("html").available is True


# --------------------------------------------------------------- doctor ------
def test_doctor_json_emits_checks() -> None:
    from outsearch.cli import run_checks

    checks = run_checks(Config.load())
    names = {c.name for c in checks}
    assert {"python", "network", "cache", "searxng"} <= names
    assert any(c.name == "python" and c.status == "ok" for c in checks)


# --------------------------------------------------------------- rust accel --
def test_rust_accel_falls_back_when_disabled(monkeypatch) -> None:
    import importlib

    import outsearch.rust_accel as rust_accel

    monkeypatch.setenv("OUTSEARCH_DISABLE_RUST", "1")
    importlib.reload(rust_accel)
    scores = rust_accel.bm25_scores("python asyncio", ["python asyncio event loop", "cooking pasta"])
    assert scores[0] > scores[1]
    chunks = rust_accel.chunk_text("Sentence one. " * 200, max_chars=200, overlap=20)
    assert len(chunks) > 1
    monkeypatch.delenv("OUTSEARCH_DISABLE_RUST", raising=False)
    importlib.reload(rust_accel)


def test_dedup_keeps_distinct_numeric_facts() -> None:
    from outsearch.ranking.dedup import deduplicate_results

    results = [
        SearchResult(title=f"Python {version}", url=f"https://docs.python.org/{version}", snippet=f"Python {version} release notes with new features", score=1.0)
        for version in ("3.11", "3.12", "3.13")
    ]
    kept, removed = deduplicate_results(results)
    assert len(kept) == 3 and removed == 0


def test_doctor_json_is_serialisable(capsys) -> None:
    import json as _json

    from outsearch.cli import doctor_main

    code = doctor_main(["--json"])
    output = capsys.readouterr().out
    payload = _json.loads(output)
    assert "checks" in payload and len(payload["checks"]) >= 4
    assert code in (0, 1)
