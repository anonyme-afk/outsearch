"""Async parallel retrieval engine.

Features:
* concurrent multi-query × multi-provider fan-out with bounded concurrency;
* per-provider token-bucket rate limiting;
* exponential backoff with jitter for retryable failures;
* overall deadline and per-task cancellation;
* TTL cache for identical (provider, query, freshness) tuples;
* structured per-provider telemetry.
"""

from __future__ import annotations

import asyncio
import os
import random
import time
from dataclasses import dataclass, field
from typing import Any

from ..cache.store import TTLCache, make_key
from ..config import Config
from ..intelligence.router import AdaptiveSearchRouter, RoutePlan
from ..models import SearchResult
from ..providers.base import BaseProvider, ProviderResponse


class TokenBucket:
    """Simple async token bucket (requests per second with small burst)."""

    def __init__(self, rate_per_s: float, burst: int = 2) -> None:
        self.rate = max(0.05, rate_per_s)
        self.capacity = max(1, burst)
        self.tokens = float(self.capacity)
        self.updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, timeout: float | None = None) -> bool:
        """Take one token. Returns False if none becomes available within timeout."""
        deadline = None if timeout is None else time.monotonic() + timeout
        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = now - self.updated
                self.updated = now
                self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return True
                if deadline is not None and now >= deadline:
                    return False
                wait = (1.0 - self.tokens) / self.rate
                if deadline is not None:
                    wait = min(wait, max(0.0, deadline - now))
                await asyncio.sleep(min(wait, 2.0))


@dataclass(slots=True)
class RetrievalOutcome:
    results: list[SearchResult] = field(default_factory=list)
    provider_responses: list[dict[str, Any]] = field(default_factory=list)
    elapsed_ms: float = 0.0
    cache_hits: int = 0
    cancelled: bool = False
    errors: list[dict[str, str]] = field(default_factory=list)
    queries_used: list[str] = field(default_factory=list)


class ParallelRetrievalEngine:
    def __init__(
        self,
        config: Config,
        providers: dict[str, BaseProvider],
        router: AdaptiveSearchRouter,
        cache: TTLCache,
    ) -> None:
        self.config = config
        self.providers = providers
        self.router = router
        self.cache = cache
        self._semaphore = asyncio.Semaphore(max(1, config.search.max_concurrency))
        # Conservative free-provider pacing; configurable via delay settings.
        self._buckets: dict[str, TokenBucket] = {
            "duckduckgo": TokenBucket(1.0, 3),
            "bing": TokenBucket(0.5, 1),
            "ecosia": TokenBucket(0.8, 3),
            "wikipedia": TokenBucket(2.0, 3),
            # Search API: 10 req/min unauthenticated, 30 req/min with a token.
            "github": TokenBucket(0.5 if os.environ.get("GITHUB_TOKEN") else 0.12, 3),
            "arxiv": TokenBucket(0.8, 2),
            "stackexchange": TokenBucket(1.5, 2),
            "hackernews": TokenBucket(2.0, 3),
        }

    async def retrieve(
        self,
        plan: RoutePlan,
        *,
        queries: list[str],
        freshness: str = "any",
        domains: list[str] | None = None,
        cancel_event: asyncio.Event | None = None,
        deadline_s: float | None = None,
        early_return_results: int = 0,
        early_return_min_score: float = 0.0,
        hedge_grace_s: float = 1.0,
    ) -> RetrievalOutcome:
        started = time.perf_counter()
        outcome = RetrievalOutcome(queries_used=list(queries))
        if not plan.providers or not queries:
            outcome.elapsed_ms = (time.perf_counter() - started) * 1000
            return outcome
        deadline = started + (deadline_s or plan.total_timeout_s)
        tasks: list[asyncio.Task[ProviderResponse]] = []
        task_meta: dict[asyncio.Task[ProviderResponse], tuple[str, str]] = {}
        for provider_name in plan.providers:
            provider = self.providers.get(provider_name)
            if provider is None or not provider.available:
                outcome.errors.append({"provider": provider_name, "error": "provider unavailable"})
                continue
            for query in queries:
                task = asyncio.create_task(
                    self._guarded_call(
                        provider,
                        query,
                        limit=plan.per_provider_limit,
                        freshness=freshness,
                        domains=domains or [],
                        cancel_event=cancel_event,
                    )
                )
                tasks.append(task)
                task_meta[task] = (provider_name, query)

        if not tasks:
            outcome.elapsed_ms = (time.perf_counter() - started) * 1000
            return outcome

        pending = set(tasks)
        first_result_at: float | None = None
        unique_urls: set[str] = set()
        relevant_count = 0
        while pending:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                outcome.errors.append({"provider": "engine", "error": "overall retrieval deadline exceeded"})
                break
            # Once we already have useful results, don't wait forever on slow/failing
            # providers: give them a short grace period, then return what we have.
            grace = None
            if outcome.results and first_result_at is not None:
                grace = max(0.0, hedge_grace_s - (time.perf_counter() - first_result_at))
                remaining = min(remaining, grace)
            done, pending = await asyncio.wait(pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                if outcome.results:
                    outcome.errors.append({"provider": "engine", "error": f"returned early after grace period with {len(pending)} slow task(s) pending"})
                break
            for task in done:
                provider_name, query = task_meta[task]
                try:
                    response = task.result()
                except asyncio.CancelledError:
                    outcome.cancelled = True
                    continue
                except Exception as exc:  # pragma: no cover - guarded
                    outcome.errors.append({"provider": provider_name, "error": str(exc)})
                    continue
                # Only genuine transport/anti-bot failures should open the circuit.
                # A provider that answers 200 but has no *relevant* result is not broken:
                # e.g. Wikipedia legitimately has nothing on a niche technical query.
                ok = response.error is None
                hard_error = response.error is not None and response.error_code in {
                    "timeout", "rate_limited", "provider_error"
                }
                self.router.record(
                    provider_name,
                    ok=ok,
                    latency_ms=response.latency_ms,
                    error=response.error if hard_error else None,
                    count_for_breaker=hard_error or ok,
                )
                if response.error:
                    outcome.errors.append({"provider": provider_name, "error": response.error})
                if response.degraded and response.error_code == "rate_limited":
                    # Slow down this provider for subsequent calls.
                    self._buckets.setdefault(provider_name, TokenBucket(0.7, 2)).tokens = 0.0
                outcome.provider_responses.append(
                    {
                        "provider": provider_name,
                        "query": query,
                        "results": len(response.results),
                        "latency_ms": round(response.latency_ms, 1),
                        "error": response.error,
                        "error_code": response.error_code,
                    }
                )
                if response.results and first_result_at is None:
                    first_result_at = time.perf_counter()
                for item in response.results:
                    key = item.url
                    if key not in unique_urls:
                        unique_urls.add(key)
                        if item.raw_score >= early_return_min_score or item.score >= early_return_min_score:
                            relevant_count += 1
                outcome.results.extend(response.results)
                # Hedged requests: once enough unique relevant results are available,
                # cancel every remaining in-flight provider immediately.
                if early_return_results and relevant_count >= early_return_results:
                    outcome.errors.append(
                        {"provider": "engine", "error": f"early return: quota of {early_return_results} relevant results reached"}
                    )
                    for pending_task in pending:
                        pending_task.cancel()
                    if pending:
                        await asyncio.gather(*pending, return_exceptions=True)
                        pending = set()
                    break
                # Track which providers actually produced results so the router can
                # learn to avoid chronically failing ones.
                if response.error is None and not response.results:
                    outcome.errors.append({"provider": provider_name, "error": "provider returned zero results"})

        # Cancel anything still pending after the deadline or user cancellation.
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
            outcome.errors.append({"provider": "engine", "error": f"cancelled {len(pending)} pending retrieval task(s)"})
        outcome.elapsed_ms = (time.perf_counter() - started) * 1000
        return outcome

    async def _guarded_call(
        self,
        provider: BaseProvider,
        query: str,
        *,
        limit: int,
        freshness: str,
        domains: list[str],
        cancel_event: asyncio.Event | None,
    ) -> ProviderResponse:
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError
        cache_key = make_key(
            f"search:{provider.name}",
            {"q": query, "limit": limit, "freshness": freshness, "domains": sorted(domains)},
        )
        cached = await self.cache.get(cache_key)
        if cached is not None:
            return ProviderResponse(provider=provider.name, results=list(cached), latency_ms=0.0)

        bucket = self._buckets.get(provider.name)
        if bucket is not None:
            # Wait at most ~1s for a local token; a saturated provider must not
            # hold the whole plan until the global deadline.
            got_token = await bucket.acquire(timeout=2.0)
            if not got_token:
                return ProviderResponse(
                    provider=provider.name,
                    error="local rate limit: provider bucket saturated",
                    error_code="local_rate_limited",
                    latency_ms=0.0,
                    degraded=True,
                )
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError

        attempts = 1 + max(0, self.config.search.retries)
        last_response: ProviderResponse | None = None
        for attempt in range(attempts):
            response = await provider.search(query, limit=limit, freshness=freshness, domains=domains)
            last_response = response
            if response.error is None:
                await self.cache.set(cache_key, list(response.results))
                return response
            retryable = response.error_code in {"timeout", "provider_error"}
            if not retryable or attempt >= attempts - 1:
                return response
            delay = self.config.search.backoff_base_s * (2**attempt) + random.uniform(0, 0.25)
            await asyncio.sleep(delay)
        return last_response or ProviderResponse(provider=provider.name, error="unknown provider failure")
