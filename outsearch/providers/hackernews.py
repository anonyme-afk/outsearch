"""Hacker News Algolia API provider (free, no key)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from urllib.parse import quote_plus

from ..errors import ProviderError
from ..models import SearchResult
from .base import BaseProvider, apply_domain_filter, relevance_guard


class HackerNewsProvider(BaseProvider):
    name = "hackernews"
    strengths = ("technical", "news", "scientific")
    cost = 0.0

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        if not self.config.search.hackernews_enabled:
            raise ProviderError("Hacker News provider is disabled")
        params = f"query={quote_plus(query)}&tags=story&hitsPerPage={min(max(limit, 3), 20)}"
        if freshness in {"day", "week", "month", "year"}:
            seconds = {"day": 86400, "week": 604800, "month": 2592000, "year": 31536000}[freshness]
            numeric = int(datetime.now(tz=timezone.utc).timestamp()) - seconds
            params += f"&numericFilters=created_at_i>{numeric}"
        url = f"https://hn.algolia.com/api/v1/search?{params}"
        resp = await self.fetcher.fetch(
            url,
            headers={"Accept": "application/json", "User-Agent": self.config.fetch.user_agent},
            timeout_s=self.config.search.provider_timeout_s,
            max_bytes=2_000_000,
        )
        try:
            data = json.loads(resp.text)
        except Exception as exc:
            raise ProviderError(f"Hacker News returned invalid JSON: {exc}") from exc
        results: list[SearchResult] = []
        for hit in data.get("hits", []):
            title = hit.get("title")
            if not title:
                continue
            object_id = hit.get("objectID")
            url = hit.get("url") or (f"https://news.ycombinator.com/item?id={object_id}" if object_id else None)
            if not url:
                continue
            points = hit.get("points") or 0
            comments = hit.get("num_comments") or 0
            story_url = f"https://news.ycombinator.com/item?id={object_id}" if object_id else url
            results.append(
                SearchResult(
                    title=str(title),
                    url=url,
                    snippet=f"Hacker News · {points} points · {comments} comments · discussion: {story_url}",
                    provider="hackernews",
                    published=hit.get("created_at"),
                    metadata={"points": points, "comments": comments, "discussion": story_url},
                )
            )
        relevant = relevance_guard(query, apply_domain_filter(results, domains))
        if not relevant:
            raise ProviderError("Hacker News returned only off-topic results")
        return relevant[:limit]
