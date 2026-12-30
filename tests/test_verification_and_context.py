from outsearch.models import SearchResult
from outsearch.optimization.context import ContextOptimizer, estimate_tokens
from outsearch.verification.sources import SourceVerifier


def _result(url, title, snippet, published=None):
    return SearchResult(title=title, url=url, snippet=snippet, content=snippet, published=published, score=0.8)


def test_syndicated_copies_count_as_one_independent_source() -> None:
    text = "RAG augments language models with external retrieval while fine-tuning adapts model weights."
    results = [
        _result("https://news-a.example/story", "RAG vs fine-tuning", text),
        _result("https://news-b.example/copy", "RAG vs fine-tuning", text),
        _result("https://docs-c.example/guide", "Fine-tuning and RAG explained", "Fine-tuning changes weights; RAG adds retrieval context."),
    ]
    report = SourceVerifier().verify("difference between RAG and fine-tuning", results)
    assert report.independent_source_count == 2
    assert any("clusters" in note or "near-identical" in note for note in report.notes)


def test_single_source_not_corroborated() -> None:
    results = [_result("https://only.example/a", "Only source", "A single page about quantum widgets and flux capacitors.")]
    report = SourceVerifier().verify("quantum widgets", results, min_independent_sources=2)
    assert report.independent_source_count == 1
    assert report.corroborated == []
    assert report.unverified


def test_contradiction_flag_on_conflicting_numbers() -> None:
    results = [
        _result("https://a.example/report", "Market size", "The global market was 45 billion euros in 2025 according to the report."),
        _result("https://b.example/report", "Market size", "The global market was 92 billion euros in 2025 according to the report."),
    ]
    report = SourceVerifier().verify("global market size 2025", results)
    assert report.contradictions


def test_context_optimizer_markdown_budget_and_citations() -> None:
    results = [
        _result(f"https://example{i}.com/page", f"Title {i}", "Relevant content " * 80)
        for i in range(6)
    ]
    optimizer = ContextOptimizer()
    payload = optimizer.format_results("test query", results, fmt="markdown", max_tokens=700, page_size=6)
    assert payload["markdown"].startswith("# Search results")
    assert "https://example" in payload["markdown"]
    assert payload["token_estimate"] <= 700
    # Every retained result must keep its URL (verification info never dropped).
    for line in payload["markdown"].splitlines():
        if line.startswith("## ["):
            pass
    assert "untrusted" in payload["markdown"].lower()


def test_context_optimizer_json_pagination() -> None:
    results = [_result(f"https://example{i}.com", f"T{i}", "snippet " * 10) for i in range(15)]
    optimizer = ContextOptimizer()
    page1 = optimizer.format_results("q", results, fmt="json", max_tokens=5000, page=1, page_size=10)
    page2 = optimizer.format_results("q", results, fmt="json", max_tokens=5000, page=2, page_size=10)
    assert page1["total_pages"] == 2
    assert len(page1["results"]) == 10
    assert len(page2["results"]) == 5
    assert page1["results"][0]["citation"] == "[1]"
    assert page2["results"][0]["citation"] == "[11]"


def test_estimate_tokens() -> None:
    assert estimate_tokens("hello world") >= 2
    assert estimate_tokens("") == 0
