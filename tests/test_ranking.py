import pytest

from outsearch.models import SearchResult, canonical_url
from outsearch.ranking.bm25 import bm25_scores
from outsearch.ranking.dedup import deduplicate_results
from outsearch.ranking.dense import cosine_similarity, dense_scores, embed_text
from outsearch.ranking.fusion import minmax, reciprocal_rank_fusion
from outsearch.ranking.hybrid import HybridRanker
from outsearch.ranking.source_quality import freshness_score, source_quality


def test_bm25_orders_relevant_first() -> None:
    docs = [
        "Python asyncio event loop concurrency",
        "Baking sourdough bread at home",
        "Asyncio is a Python library for concurrent code",
    ]
    scores = bm25_scores("python asyncio", docs)
    assert scores[0] > scores[1]
    assert scores[2] > scores[1]
    # Both relevant docs have the same length and term frequencies, so equal scores are expected.
    assert scores[0] == pytest.approx(scores[2])
    # A longer relevant document must score lower than a shorter one with the same terms.
    longer = bm25_scores("python asyncio", [docs[0], docs[0] + " extra words that dilute the score"])
    assert longer[0] > longer[1]


def test_bm25_empty_documents() -> None:
    assert bm25_scores("x", []) == []
    assert bm25_scores("", ["a", "b"]) == [0.0, 0.0]


def test_dense_embeddings_are_deterministic_and_normalised() -> None:
    a = embed_text("retrieval augmented generation", 128)
    b = embed_text("retrieval augmented generation", 128)
    assert a == b
    assert abs(sum(v * v for v in a) - 1.0) < 1e-6
    assert cosine_similarity(embed_text("cat dog", 64), embed_text("cat dog", 64)) > 0.99


def test_dense_scores() -> None:
    scores = dense_scores("machine learning", ["machine learning models", "cooking recipes"])
    assert scores[0] > scores[1]


def test_rrf_and_minmax() -> None:
    fused = reciprocal_rank_fusion([["a", "b"], ["b", "a"]], k=60)
    assert fused["a"] == fused["b"]
    assert minmax([1.0, 2.0, 3.0]) == [0.0, 0.5, 1.0]
    assert minmax([2.0, 2.0]) == [1.0, 1.0]


def test_source_quality_and_freshness() -> None:
    assert source_quality("docs.python.org") > source_quality("unknown-blog.example")
    assert source_quality("facebook.com") < 0.5
    assert freshness_score("2026-12-01") > freshness_score("2010-01-01")
    assert freshness_score(None) == 0.5


def test_canonical_url() -> None:
    assert canonical_url("https://www.Example.com/a/?utm_source=x&b=2") == "https://example.com/a?b=2"


def test_deduplication_merges_url_and_near_duplicates() -> None:
    results = [
        SearchResult(title="Same Page", url="https://example.com/a", snippet="hello world " * 20, score=0.9),
        SearchResult(title="Same Page", url="https://www.example.com/a/", snippet="hello world " * 20, score=0.8),
        SearchResult(title="Other", url="https://other.com/b", snippet="completely different content here", score=0.7),
    ]
    kept, removed = deduplicate_results(results)
    assert removed == 1
    assert len(kept) == 2


def test_hybrid_rank_diversity_and_scores() -> None:
    results = [
        SearchResult(title="Python asyncio guide", url="https://docs.python.org/3/library/asyncio.html", snippet="asyncio library", provider="duckduckgo", score=0.0),
        SearchResult(title="Python asyncio guide duplicate", url="https://docs.python.org/3/library/asyncio-task.html", snippet="asyncio tasks", provider="duckduckgo", score=0.0),
        SearchResult(title="Python asyncio tutorial", url="https://realpython.com/async-io-python/", snippet="asyncio tutorial", provider="bing", score=0.0),
        SearchResult(title="Unrelated cooking", url="https://cooking.example/recipe", snippet="pasta", provider="bing", score=0.0),
    ]
    ranked, stats = HybridRanker().rank("python asyncio", results)
    assert ranked
    assert stats["distinct_domains"] >= 2
    # Scores must be finite and within a sane range.
    assert all(0.0 <= r.score <= 2.0 for r in ranked)
    assert any("bm25" in r.signals for r in ranked)
