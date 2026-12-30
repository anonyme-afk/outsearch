"""High-level search engine assembling intelligence, routing, retrieval and ranking."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Any

from ..cache.disk import DiskCache
from ..cache.store import TTLCache
from ..config import Config
from ..errors import ValidationError
from ..extraction.extractor import Extractor, ExtractorOptions
from ..fetch import Fetcher
from ..intelligence.query_intelligence import QueryAnalysis, analyze_query
from ..intelligence.router import AdaptiveSearchRouter, RoutePlan
from ..models import SearchIntent, SearchResult
from ..providers.registry import build_providers as _build
from ..ranking.hybrid import HybridRanker


@dataclass(slots=True)
class SearchOutcome:
    query: str
    results: list[SearchResult]
    analysis: QueryAnalysis
    plan: RoutePlan
    stats: dict[str, Any] = field(default_factory=dict)
    provider_responses: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)


class SearchEngine:
    """Owns the shared fetcher/cache and exposes search, news and deep modes."""

    def __init__(self, config: Config | None = None, *, fetcher: Fetcher | None = None) -> None:
        self.config = config or Config.load()
        self.fetcher = fetcher or Fetcher(self.config.fetch)
        self.cache = TTLCache(
            ttl_s=self.config.fetch.cache_ttl_s, max_entries=self.config.fetch.cache_max_entries
        )
        self.providers = _build(self.config, self.fetcher)
        self.router = AdaptiveSearchRouter(self.config, self.providers)
        self.ranker = HybridRanker(self.config.ranking)
        self.disk_cache = DiskCache(self.config.fetch.cache_db)
        self.extractor = Extractor(
            self.fetcher,
            playwright_timeout_ms=self.config.fetch.playwright_timeout_ms,
            disk_cache=self.disk_cache,
            cache_mode=os.environ.get("OUTSEARCH_EXTRACT_CACHE", "auto"),
        )
        from .parallel import ParallelRetrievalEngine

        self.retrieval = ParallelRetrievalEngine(self.config, self.providers, self.router, self.cache)

    async def close(self) -> None:
        await self.fetcher.close()
        try:
            self.disk_cache.close()
        except Exception:
            pass

    async def search(
        self,
        query: str,
        *,
        limit: int | None = None,
        freshness: str = "any",
        domains: list[str] | None = None,
        providers: list[str] | None = None,
        include_content: bool = False,
        expand: bool | None = None,
        intent_override: str | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> SearchOutcome:
        if not query or not query.strip():
            raise ValidationError("query must not be empty")
        limit = max(1, min(limit or self.config.search.default_limit, self.config.search.max_limit))
        profile = self.config.search.profile()
        analysis = analyze_query(query)
        if intent_override:
            try:
                analysis.intent = SearchIntent(intent_override)
            except ValueError as exc:
                raise ValidationError(f"Unknown intent: {intent_override}") from exc
        if freshness == "any" and analysis.needs_freshness:
            freshness = analysis.freshness.value

        plan = self.router.plan(
            query=query,
            intent=analysis.intent.value,
            freshness=freshness,
            suggested=analysis.suggested_providers,
            requested_providers=providers,
            limit=limit,
        )
        queries = [query]
        expand_enabled = expand if expand is not None else (plan.use_expansion and profile.expand)
        if expand_enabled and analysis.sub_queries:
            queries = analysis.sub_queries[:3]

        # Deadline propagation: the discovery phase gets its own budget, and
        # early return cancels slow providers once enough relevant results exist.
        discovery_deadline = min(plan.total_timeout_s, profile.discovery_budget_s)
        outcome = await self.retrieval.retrieve(
            plan,
            queries=queries,
            freshness=freshness,
            domains=domains,
            cancel_event=cancel_event,
            deadline_s=discovery_deadline,
            early_return_results=profile.early_return_results,
            early_return_min_score=self.config.search.early_return_min_score,
            hedge_grace_s=self.config.search.hedge_grace_s,
        )
        ranked, rank_stats = self.ranker.rank(
            query, outcome.results, expanded_queries=queries, deduplicate=True, diversity=True
        )
        # Optional full-content enrichment for the top results.
        if include_content:
            top = ranked[: min(limit, profile.max_sources)]
            try:
                await asyncio.wait_for(
                    asyncio.gather(*(self._enrich(result, cancel_event) for result in top), return_exceptions=True),
                    timeout=profile.extraction_budget_s,
                )
            except TimeoutError:
                outcome.errors.append({"provider": "engine", "error": "extraction budget exceeded; partial content kept"})
            ranked, rank_stats = self.ranker.rank(
                query, ranked, expanded_queries=queries, deduplicate=False, diversity=True
            )

        stats = {
            "mode": profile.name,
            "elapsed_ms": round(outcome.elapsed_ms, 1),
            "queries_used": queries,
            "providers_planned": plan.providers,
            "providers_responded": sorted({r["provider"] for r in outcome.provider_responses}),
            "cache_hits": outcome.cache_hits,
            **rank_stats,
        }
        return SearchOutcome(
            query=query,
            results=ranked[:limit],
            analysis=analysis,
            plan=plan,
            stats=stats,
            provider_responses=outcome.provider_responses,
            errors=outcome.errors,
        )

    async def _enrich(self, result: SearchResult, cancel_event: asyncio.Event | None) -> None:
        if cancel_event is not None and cancel_event.is_set():
            return
        try:
            page = await self.extractor.extract(
                result.url,
                options=ExtractorOptions(max_chars=12000, include_links=False, render_js=False),
            )
            if page.text:
                result.content = page.text[:12000]
                result.metadata["plain_text"] = page.text[:12000]
                result.snippet = (page.text[:500] if not result.snippet else result.snippet)
                result.published = result.published or page.published
                result.metadata["extraction_method"] = page.method
                result.metadata["final_url"] = page.final_url
                if page.metadata.get("untrusted_content_warnings"):
                    result.metadata["untrusted_content_warnings"] = page.metadata["untrusted_content_warnings"]
        except Exception as exc:
            result.metadata["enrich_error"] = str(exc)[:200]

    async def news(
        self,
        query: str,
        *,
        limit: int | None = None,
        freshness: str = "week",
        domains: list[str] | None = None,
        providers: list[str] | None = None,
    ) -> SearchOutcome:
        # Prefer providers with news strength, keep the same ranking pipeline.
        return await self.search(
            query,
            limit=limit,
            freshness=freshness,
            domains=domains,
            providers=providers,
            intent_override=SearchIntent.NEWS.value,
            expand=True,
        )

    async def deep_search(
        self,
        query: str,
        *,
        limit: int | None = None,
        freshness: str = "any",
        domains: list[str] | None = None,
        providers: list[str] | None = None,
    ) -> SearchOutcome:
        return await self.search(
            query,
            limit=limit,
            freshness=freshness,
            domains=domains,
            providers=providers,
            intent_override=SearchIntent.DEEP.value,
            expand=True,
        )

    def health(self) -> dict[str, Any]:
        return {
            "providers": {name: p.available for name, p in self.providers.items()},
            "provider_stats": self.router.snapshot(),
            "cache": self.cache.stats(),
            "disk_cache": self.disk_cache.stats_sync(),
        }
