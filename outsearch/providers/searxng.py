"""SearXNG provider: uses a self-hosted or public instance's JSON API."""

from __future__ import annotations

import json
from urllib.parse import quote_plus

from ..errors import ProviderError, RateLimitedError
from ..models import SearchResult
from .base import BaseProvider, apply_domain_filter

_FRESHNESS = {"day": "day", "week": "week", "month": "month", "year": "year"}


class SearXNGProvider(BaseProvider):
    name = "searxng"
    strengths = ("general", "news", "technical", "documentary")
    cost = 0.0

    @property
    def available(self) -> bool:
        return bool(self.config.search.searx_url)

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        base = (self.config.search.searx_url or "").rstrip("/")
        if not base:
            raise ProviderError("OUTSEARCH_SEARX_URL is not configured")
        params = f"q={quote_plus(query)}&format=json&categories=general&pageno=1"
        if freshness in _FRESHNESS:
            params += f"&time_range={_FRESHNESS[freshness]}"
        try:
            resp = await self.fetcher.fetch(
                f"{base}/search?{params}",
                headers={"Accept": "application/json", "User-Agent": self.config.fetch.user_agent},
                timeout_s=self.config.search.provider_timeout_s,
                max_bytes=2_000_000,
            )
            if resp.status in {403, 429}:
                raise RateLimitedError("SearXNG refused the request (JSON API may be disabled)")
            data = json.loads(resp.text)
        except RateLimitedError:
            raise
        except Exception as exc:
            raise ProviderError(f"SearXNG failed: {exc}") from exc
        results: list[SearchResult] = []
        for item in data.get("results", []):
            url = item.get("url")
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(item.get("title") or url)[:500],
                    url=url,
                    snippet=str(item.get("content") or "")[:3000],
                    provider="searxng",
                    published=item.get("publishedDate"),
                    metadata={"engine": item.get("engine"), "score": item.get("score")},
                )
            )
        return apply_domain_filter(results, domains)[:limit]
