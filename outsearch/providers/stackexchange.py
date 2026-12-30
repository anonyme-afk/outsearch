"""StackExchange API provider (free, no key, gzip JSON)."""

from __future__ import annotations

import gzip
import json
from urllib.parse import quote_plus

from ..errors import ProviderError, RateLimitedError
from ..models import SearchResult
from .base import BaseProvider, apply_domain_filter, relevance_guard


class StackExchangeProvider(BaseProvider):
    name = "stackexchange"
    strengths = ("technical", "documentary")
    cost = 0.0

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        if not self.config.search.stackexchange_enabled:
            raise ProviderError("StackExchange provider is disabled")
        url = (
            "https://api.stackexchange.com/2.3/search/advanced?"
            f"order=desc&sort=relevance&q={quote_plus(query)}&site=stackoverflow"
            f"&pagesize={min(max(limit, 3), 20)}&filter=default"
        )
        resp = await self.fetcher.fetch(
            url,
            headers={"Accept": "application/json", "User-Agent": self.config.fetch.user_agent},
            timeout_s=self.config.search.provider_timeout_s,
            max_bytes=2_000_000,
        )
        raw = resp.body
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        if resp.status == 429 or resp.status == 400:
            raise RateLimitedError(f"StackExchange refused the request ({resp.status})")
        try:
            data = json.loads(raw.decode("utf-8", errors="ignore"))
        except Exception as exc:
            raise ProviderError(f"StackExchange returned invalid JSON: {exc}") from exc
        if data.get("error_id"):
            raise ProviderError(f"StackExchange API error: {data.get('error_message')}")
        results: list[SearchResult] = []
        for item in data.get("items", []):
            link = item.get("link")
            if not link:
                continue
            title = str(item.get("title") or link)
            tags = ", ".join(item.get("tags", [])[:5])
            score = item.get("score", 0)
            answered = item.get("is_answered", False)
            snippet = f"Stack Overflow · score {score} · {'answered' if answered else 'unanswered'}"
            if tags:
                snippet += f" · tags: {tags}"
            results.append(
                SearchResult(
                    title=title,
                    url=link,
                    snippet=snippet,
                    provider="stackexchange",
                    published=str(item.get("creation_date")) if item.get("creation_date") else None,
                    metadata={"score": score, "tags": item.get("tags", [])[:8], "answered": answered},
                )
            )
        relevant = relevance_guard(query, apply_domain_filter(results, domains))
        if not relevant:
            raise ProviderError("StackExchange returned only off-topic results")
        return relevant[:limit]
