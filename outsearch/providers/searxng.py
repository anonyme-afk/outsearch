"""SearXNG provider: JSON API with multi-instance rotation.

Design
------
* ``OUTSEARCH_SEARX_URLS`` accepts a comma-separated list of instances. They are
  tried in order, round-robin rotated, so one slow/limited instance does not
  block every request.
* ``categories`` and ``language`` are configurable (``OUTSEARCH_SEARX_CATEGORIES``,
  ``OUTSEARCH_SEARX_LANGUAGE``), which lets the router ask for ``science`` or
  ``it`` when the intent requires it.
* Explicit handling of failure modes:
  - ``403``: JSON API disabled on that instance → skip it for a cooldown;
  - ``429``: rate limited → back off that instance only;
  - ``5xx``/timeout → try the next instance immediately.
* Results keep the engine name so multi-engine aggregation remains auditable.
"""

from __future__ import annotations

import json
import time
from urllib.parse import urlencode

from ..errors import ProviderError, RateLimitedError
from ..models import SearchResult
from .base import BaseProvider, apply_domain_filter, relevance_guard

_FRESHNESS = {"day": "day", "week": "week", "month": "month", "year": "year"}
# Instance cooldown after transport/API failures (seconds).
_COOLDOWN = {403: 600.0, 429: 120.0, 0: 30.0}


class SearXNGProvider(BaseProvider):
    name = "searxng"
    strengths = ("general", "news", "technical", "documentary", "scientific")
    cost = 0.0

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._cooldowns: dict[str, float] = {}
        self._cursor = 0

    def _instances(self) -> list[str]:
        configured = list(self.config.search.searx_urls)
        if not configured and self.config.search.searx_url:
            configured = [self.config.search.searx_url.rstrip("/")]
        return [u.rstrip("/") for u in configured if u]

    @property
    def available(self) -> bool:
        return bool(self._instances())

    def _ordered(self) -> list[str]:
        now = time.monotonic()
        instances = self._instances()
        if not instances:
            return []
        start = self._cursor % len(instances)
        rotated = instances[start:] + instances[:start]
        self._cursor += 1
        healthy = [u for u in rotated if self._cooldowns.get(u, 0.0) <= now]
        # If every instance is cooling down, still try the least-recently failed one
        # rather than failing immediately (the caller sees a clear provider error).
        return healthy or rotated

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        instances = self._ordered()
        if not instances:
            raise ProviderError("OUTSEARCH_SEARX_URL(S) is not configured")
        last_error = "no instance responded"
        for base in instances:
            params = {
                "q": query,
                "format": "json",
                "pageno": "1",
                "categories": self.config.search.searx_categories or "general",
            }
            if self.config.search.searx_language:
                params["language"] = self.config.search.searx_language
            if freshness in _FRESHNESS:
                params["time_range"] = _FRESHNESS[freshness]
            url = f"{base}/search?{urlencode(params)}"
            try:
                resp = await self.fetcher.fetch(
                    url,
                    headers={"Accept": "application/json", "User-Agent": self.config.fetch.user_agent},
                    timeout_s=self.config.search.provider_timeout_s,
                    max_bytes=2_000_000,
                    retries=0,
                )
            except Exception as exc:
                self._cooldowns[base] = time.monotonic() + _COOLDOWN[0]
                last_error = f"{base}: {type(exc).__name__}"
                continue
            if resp.status == 403:
                self._cooldowns[base] = time.monotonic() + _COOLDOWN[403]
                last_error = f"{base}: 403 (JSON API disabled on this instance)"
                continue
            if resp.status == 429:
                self._cooldowns[base] = time.monotonic() + _COOLDOWN[429]
                last_error = f"{base}: 429 (rate limited)"
                continue
            if resp.status >= 500:
                self._cooldowns[base] = time.monotonic() + _COOLDOWN[0]
                last_error = f"{base}: HTTP {resp.status}"
                continue
            if resp.status != 200:
                last_error = f"{base}: HTTP {resp.status}"
                continue
            try:
                data = json.loads(resp.text)
            except json.JSONDecodeError:
                self._cooldowns[base] = time.monotonic() + _COOLDOWN[0]
                last_error = f"{base}: invalid JSON"
                continue
            if not isinstance(data, dict):
                last_error = f"{base}: unexpected payload"
                continue
            self._cooldowns.pop(base, None)
            results: list[SearchResult] = []
            for item in data.get("results", []):
                link = item.get("url")
                if not link:
                    continue
                results.append(
                    SearchResult(
                        title=str(item.get("title") or link)[:500],
                        url=link,
                        snippet=str(item.get("content") or "")[:3000],
                        provider="searxng",
                        published=item.get("publishedDate"),
                        metadata={"engine": item.get("engine"), "score": item.get("score"), "instance": base},
                    )
                )
            relevant = relevance_guard(query, apply_domain_filter(results, domains))
            if relevant:
                return relevant[:limit]
            last_error = f"{base}: no relevant results"
        if "429" in last_error:
            raise RateLimitedError(f"SearXNG rate limited: {last_error}")
        raise ProviderError(f"SearXNG failed on all instances: {last_error}")

    def health(self) -> dict[str, object]:
        now = time.monotonic()
        return {
            "instances": [
                {
                    "url": instance,
                    "cooldown_remaining_s": round(max(0.0, self._cooldowns.get(instance, 0.0) - now), 1),
                }
                for instance in self._instances()
            ],
            "categories": self.config.search.searx_categories,
            "language": self.config.search.searx_language or "auto",
        }
