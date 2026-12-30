"""Reproducible outsearch demo on real free sources.

Scenarios:
    default   — full pipeline on a complex question (intent → routing → parallel
                retrieval → extraction → dedup → ranking → verification → LLM output)
    technical — technical documentation question
    news      — recent news query
    research  — recursive sourced research report
    extract   — single-page deep extraction
    crawl     — bounded crawl with limits

Usage:
    python scripts/demo.py
    python scripts/demo.py --scenario technical
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from outsearch.config import Config
from outsearch.engine import OutsearchEngine


def _section(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


async def scenario_default(engine: OutsearchEngine) -> None:
    question = "What is the Model Context Protocol and why is it useful for AI agents?"
    _section("1. Question")
    print(question)

    _section("2. Query intelligence")
    analysis = engine.search_engine.router  # noqa: F841 (ensure engine ready)
    from outsearch.intelligence.query_intelligence import analyze_query

    analysis = analyze_query(question)
    print(json.dumps(analysis.to_dict(), ensure_ascii=False, indent=2))

    _section("3-7. Search, routing, parallel retrieval, extraction, dedup, ranking")
    started = time.perf_counter()
    outcome = await engine.search_engine.search(question, limit=8, include_content=True)
    print(f"Elapsed: {time.perf_counter() - started:.2f}s")
    print("Providers planned:", outcome.plan.providers)
    print("Route reasons:", outcome.plan.reasons)
    print("Provider responses:")
    for response in outcome.provider_responses:
        print("  ", response)
    print("Stats:", json.dumps(outcome.stats, ensure_ascii=False, indent=2))
    print("Ranked results:")
    for index, result in enumerate(outcome.results[:6], start=1):
        print(f"  [{index}] {result.score:.3f} {result.domain:22} {result.title[:70]}")

    _section("8. Source verification")
    report = engine.verifier.verify(question, outcome.results)
    print("Independent sources:", report.independent_source_count)
    print("Corroborated topics:", [item["topic"] for item in report.corroborated[:5]])
    print("Unverified topics:", [item["topic"] for item in report.unverified[:5]])
    print("Contradictions:", len(report.contradictions))
    for source in report.sources[:4]:
        print(f"  {source['source_id']} {source['domain']} {source['url']}")

    _section("9. LLM-optimized output")
    formatted = await engine.web_search(question, limit=5, format="markdown", max_tokens=1800, include_content=True)
    print(formatted["markdown"][:3500])
    print("\nToken estimate:", formatted["token_estimate"])


async def scenario_technical(engine: OutsearchEngine) -> None:
    question = "python asyncio create task documentation"
    _section("Technical search")
    result = await engine.web_search(question, limit=5, format="json", max_tokens=2500)
    print("Intent:", result["analysis"]["intent"], "| providers:", result["route"]["providers"])
    for item in result["results"]:
        print(f"  {item['score']:.3f} {item['url']} — {item['title'][:70]}")


async def scenario_news(engine: OutsearchEngine) -> None:
    question = "latest news artificial intelligence regulation Europe"
    _section("News search")
    result = await engine.news_search(question, limit=5, format="json", max_tokens=2500)
    print("Intent:", result["analysis"]["intent"], "| freshness:", result["analysis"]["freshness"])
    for item in result["results"]:
        print(f"  {item['score']:.3f} {item.get('published') or 'n/a':20} {item['url']}")


async def scenario_research(engine: OutsearchEngine) -> None:
    question = "What is the difference between RAG and fine-tuning for LLMs?"
    _section("Recursive research")
    report = await engine.research(question, max_subqueries=3, max_sources=5, time_budget_s=50)
    print("Sub-queries:", report["sub_queries"])
    print("Stats:", json.dumps({k: report["stats"].get(k) for k in ["elapsed_ms", "independent_sources", "raw_results", "within_budget"]}, indent=2))
    print("\n" + report["synthesis"][:3500])


async def scenario_extract(engine: OutsearchEngine) -> None:
    url = "https://docs.python.org/3/library/asyncio-task.html"
    _section("Deep extraction")
    page = await engine.web_extract(url, include_links=False, max_chars=4000)
    print("Method:", page["method"], "| status:", page["status_code"], "| title:", page["title"])
    print("Markdown preview:\n", page["markdown"][:1500])


async def scenario_crawl(engine: OutsearchEngine) -> None:
    url = "https://modelcontextprotocol.io/"
    _section("Bounded crawl")
    result = await engine.web_crawl(url, max_pages=3, max_depth=1, discover_sitemap=True, resume=False)
    print("Stats:", json.dumps(result["stats"], indent=2))
    for page in result["pages"]:
        print(f"  {page['url']} — {page['title'][:60]} ({page['method']})")


SCENARIOS = {
    "default": scenario_default,
    "technical": scenario_technical,
    "news": scenario_news,
    "research": scenario_research,
    "extract": scenario_extract,
    "crawl": scenario_crawl,
}


async def main() -> int:
    parser = argparse.ArgumentParser(description="outsearch real demo")
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), default="default")
    args = parser.parse_args()
    engine = OutsearchEngine(Config.load())
    try:
        await SCENARIOS[args.scenario](engine)
    finally:
        await engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
