"""Reproducible outsearch benchmark runner.

Usage:
    python -m outsearch.benchmarks.run --limit 10 --types factual,technical
    python -m outsearch.benchmarks.run --compare-commercial

Commercial adapters (Tavily/Exa/Firecrawl) are only queried when their API key is
present. Missing keys are reported explicitly; the runner never fabricates
comparison numbers.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..config import Config
from ..engine import OutsearchEngine
from ..fetch import Fetcher
from ..providers.registry import build_providers
from .metrics import (
    QueryScore,
    grade,
    mrr,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    summarize,
)

DATA_PATH = Path(__file__).parent / "data" / "queries.json"
DATA_500_PATH = Path(__file__).parent / "data" / "queries_500.jsonl"
RESULTS_DIR = Path(__file__).parent / "results"


def load_queries(types: list[str] | None = None, dataset: str | None = None) -> list[dict[str, Any]]:
    """Load a dataset. ``dataset`` may be a path or one of ``small``/``500``."""
    if dataset in (None, "small"):
        data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        queries = data["queries"]
    else:
        path = DATA_500_PATH if dataset == "500" else Path(dataset)
        if path.suffix == ".jsonl":
            queries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        else:
            queries = json.loads(path.read_text(encoding="utf-8"))["queries"]
    if types:
        queries = [q for q in queries if q["type"] in types]
    return queries


async def run_outsearch(
    queries: list[dict[str, Any]],
    *,
    limit: int,
    include_extraction: bool,
    include_crawl: bool,
    concurrency: int = 1,
    delay_s: float = 0.0,
) -> tuple[list[QueryScore], dict[str, Any]]:
    config = Config.load()
    engine = OutsearchEngine(config)
    scores: list[QueryScore] = []
    raw: dict[str, Any] = {}
    progress_every = max(1, len(queries) // 20)
    processed = 0
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def run_one(item: dict[str, Any]) -> tuple[QueryScore, dict[str, Any]]:
        qtype = item["type"]
        started = time.perf_counter()
        entry: dict[str, Any] = {"id": item["id"], "type": qtype, "query": item["query"]}
        try:
            if qtype in {"extraction", "crawl"} and not (include_extraction if qtype == "extraction" else include_crawl):
                entry.update({"ok": True, "skipped": True, "reason": f"{qtype} disabled by flag"})
                return (
                    QueryScore(
                        query_id=item["id"], query_type=qtype, recall=0.0, precision=0.0, ndcg=0.0,
                        mrr=0.0, latency_ms=0.0, result_count=0, duplicate_ratio=0.0,
                        domain_diversity=0, errors=0,
                    ),
                    entry,
                )
            if qtype == "extraction":
                page = await engine.web_extract(item["url"], include_links=False, max_chars=20000)
                text = f"{page.get('title', '')} {page.get('markdown', '')}".lower()
                term_hits = [t for t in item["expected_terms"] if t.lower() in text]
                from .extraction_metrics import score_extraction

                quality = score_extraction(
                    item.get("url", ""),
                    page.get("markdown", ""),
                    expected_terms=item["expected_terms"],
                    max_chars=20000,
                    truncated=bool(page.get("truncated")),
                    token_estimate=int(page.get("token_estimate") or 0),
                )
                entry.update(
                    {
                        "ok": True,
                        "method": page.get("method"),
                        "status": page.get("status_code"),
                        "chars": len(page.get("markdown", "")),
                        "term_recall": len(term_hits) / max(1, len(item["expected_terms"])),
                        "term_hits": term_hits,
                        "extraction_quality": quality.to_dict(),
                    }
                )
                score = QueryScore(
                    query_id=item["id"], query_type=qtype,
                    recall=len(term_hits) / max(1, len(item["expected_terms"])),
                    precision=1.0 if term_hits else 0.0,
                    ndcg=len(term_hits) / max(1, len(item["expected_terms"])),
                    mrr=1.0 if term_hits else 0.0,
                    latency_ms=(time.perf_counter() - started) * 1000,
                    result_count=1, duplicate_ratio=0.0,
                    domain_diversity=1, errors=0 if page.get("markdown") else 1,
                )
            elif qtype == "crawl":
                result = await engine.web_crawl(
                    item["url"], max_pages=3, max_depth=1, discover_sitemap=True, resume=False
                )
                joined = " ".join(page.get("markdown", "") for page in result["pages"]).lower()
                term_hits = [t for t in item["expected_terms"] if t.lower() in joined]
                entry.update(
                    {
                        "ok": True,
                        "pages": len(result["pages"]),
                        "term_recall": len(term_hits) / max(1, len(item["expected_terms"])),
                        "term_hits": term_hits,
                        "failed": len(result["failed"]),
                    }
                )
                score = QueryScore(
                    query_id=item["id"], query_type=qtype,
                    recall=len(term_hits) / max(1, len(item["expected_terms"])),
                    precision=1.0 if term_hits else 0.0,
                    ndcg=len(term_hits) / max(1, len(item["expected_terms"])),
                    mrr=1.0 if term_hits else 0.0,
                    latency_ms=(time.perf_counter() - started) * 1000,
                    result_count=len(result["pages"]), duplicate_ratio=0.0,
                    domain_diversity=len({p.get("domain") for p in result["pages"]}),
                    errors=len(result["failed"]),
                )
            else:
                outcome = await engine.search_engine.search(
                    item["query"],
                    limit=limit,
                    freshness=item.get("freshness", "any"),
                    include_content=False,
                )
                results = [r.to_dict(include_content=False) for r in outcome.results]
                latency = (time.perf_counter() - started) * 1000
                score = QueryScore(
                    query_id=item["id"],
                    query_type=qtype,
                    recall=recall_at_k(results, item["expected_domains"], item["expected_terms"], k=limit),
                    precision=precision_at_k(results, item["expected_domains"], item["expected_terms"], k=limit),
                    ndcg=ndcg_at_k(results, item["expected_domains"], item["expected_terms"], k=limit),
                    mrr=mrr(results, item["expected_domains"], item["expected_terms"]),
                    latency_ms=latency,
                    result_count=len(results),
                    duplicate_ratio=(
                        outcome.stats.get("duplicates_removed", 0) / max(1, outcome.stats.get("input_count", 1))
                    ),
                    domain_diversity=len({r["domain"] for r in results}),
                    errors=len(outcome.errors),
                )
                entry.update(
                    {
                        "ok": True,
                        "latency_ms": round(latency, 1),
                        "stats": outcome.stats,
                        "errors": outcome.errors[:3],
                        "results": results,
                        "labels": [grade(r, item["expected_domains"], item["expected_terms"]) for r in results],
                    }
                )
        except Exception as exc:
            entry.update({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return (
                QueryScore(
                    query_id=item["id"], query_type=qtype, recall=0.0, precision=0.0,
                    ndcg=0.0, mrr=0.0, latency_ms=(time.perf_counter() - started) * 1000,
                    result_count=0, duplicate_ratio=0.0, domain_diversity=0, errors=1,
                ),
                entry,
            )
        return score, entry

    async def guarded(item: dict[str, Any]) -> tuple[QueryScore, dict[str, Any]]:
        nonlocal processed
        async with semaphore:
            if delay_s > 0:
                await asyncio.sleep(delay_s)
            result = await run_one(item)
        processed += 1
        if processed % progress_every == 0 or processed == len(queries):
            print(f"[bench] {processed}/{len(queries)} queries processed", flush=True)
        return result

    try:
        results_list = await asyncio.gather(*(guarded(item) for item in queries))
        for score, entry in results_list:
            scores.append(score)
            raw[entry["id"]] = entry
    finally:
        await engine.close()
    return scores, raw


async def run_commercial(
    queries: list[dict[str, Any]],
    *,
    limit: int,
    provider_name: str,
) -> dict[str, Any]:
    """Benchmark a commercial provider with the same graded relevance labels."""
    keys = {
        "tavily": "TAVILY_API_KEY",
        "exa": "EXA_API_KEY",
        "firecrawl": "FIRECRAWL_API_KEY",
        "brave": "BRAVE_SEARCH_API_KEY",
    }
    if not os.environ.get(keys.get(provider_name, "")):
        return {
            "provider": provider_name,
            "status": "skipped",
            "reason": f"{keys.get(provider_name, 'API key')} is not set",
        }
    config = Config.load()
    fetcher = Fetcher(config.fetch)
    provider = build_providers(config, fetcher).get(provider_name)
    if provider is None:
        await fetcher.close()
        return {"provider": provider_name, "status": "skipped", "reason": "provider not available"}
    scores: list[QueryScore] = []
    raw: dict[str, Any] = {}
    try:
        for item in queries:
            if item["type"] in {"extraction", "crawl"}:
                continue
            started = time.perf_counter()
            response = await provider.search(
                item["query"], limit=limit, freshness=item.get("freshness", "any")
            )
            results = [r.to_dict(include_content=False) for r in response.results]
            scores.append(
                QueryScore(
                    query_id=item["id"], query_type=item["type"],
                    recall=recall_at_k(results, item["expected_domains"], item["expected_terms"], k=limit),
                    precision=precision_at_k(results, item["expected_domains"], item["expected_terms"], k=limit),
                    ndcg=ndcg_at_k(results, item["expected_domains"], item["expected_terms"], k=limit),
                    mrr=mrr(results, item["expected_domains"], item["expected_terms"]),
                    latency_ms=(time.perf_counter() - started) * 1000,
                    result_count=len(results), duplicate_ratio=0.0,
                    domain_diversity=len({r["domain"] for r in results}),
                    errors=1 if response.error else 0,
                )
            )
            raw[item["id"]] = {"ok": response.error is None, "error": response.error, "results": results}
    finally:
        await fetcher.close()
    return {"provider": provider_name, "status": "measured", "summary": summarize(scores), "raw": raw}


async def main_async(args: argparse.Namespace) -> int:
    types = [t.strip() for t in args.types.split(",")] if args.types else None
    queries = load_queries(types, dataset=args.dataset)
    if args.mode:
        os.environ["OUTSEARCH_MODE"] = args.mode
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    environment = {
        "run_id": run_id,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "query_count": len(queries),
        "limit": args.limit,
        "dataset": args.dataset or "small",
        "mode": args.mode or os.environ.get("OUTSEARCH_MODE", "balanced"),
        "concurrency": max(1, args.concurrency),
        "delay_s": max(0.0, args.delay),
    }
    scores, raw = await run_outsearch(
        queries,
        limit=args.limit,
        include_extraction=not args.skip_extraction,
        include_crawl=not args.skip_crawl,
        concurrency=max(1, args.concurrency),
        delay_s=max(0.0, args.delay),
    )
    search_scores = [s for s in scores if s.query_type not in {"extraction", "crawl"}]
    result: dict[str, Any] = {
        "environment": environment,
        "outsearch": {"summary": summarize(scores), "search_summary": summarize(search_scores)},
        "raw": raw,
    }
    if args.compare_commercial:
        comparisons = {}
        for name in ("tavily", "exa", "firecrawl", "brave"):
            comparisons[name] = await run_commercial(queries, limit=args.limit, provider_name=name)
        result["commercial"] = comparisons
    out_path = RESULTS_DIR / f"run_{run_id}.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "raw"}, ensure_ascii=False, indent=2))
    print(f"\nRaw results: {out_path}")
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="outsearch-bench")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--dataset", default=None, help="small (default), 500, or a path to JSON/JSONL")
    parser.add_argument("--mode", choices=["fast", "balanced", "deep"], default=None)
    parser.add_argument("--concurrency", type=int, default=1, help="parallel benchmark workers (default 1)")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds to wait between queries (politeness)")
    parser.add_argument("--types", default=None, help="Comma-separated query types")
    parser.add_argument("--skip-extraction", action="store_true")
    parser.add_argument("--skip-crawl", action="store_true")
    parser.add_argument("--compare-commercial", action="store_true")
    args = parser.parse_args(argv)
    raise SystemExit(asyncio.run(main_async(args)))


if __name__ == "__main__":
    main()
