"""Optional commercial adapters for fair benchmarking.

These are *never* required and are only enabled when the corresponding API key is
present in the environment. They let the benchmark harness query Tavily, Exa and
Firecrawl with the same query set. No service is ever simulated: if a key is
missing or a request fails, the provider reports an explicit error.
"""

from __future__ import annotations

import json
import os

from ..errors import ProviderError, RateLimitedError
from ..models import SearchResult
from .base import BaseProvider, apply_domain_filter


class TavilyProvider(BaseProvider):
    name = "tavily"
    strengths = ("general", "news", "research")
    cost = 0.8
    requires_key = True

    @property
    def available(self) -> bool:
        return bool(os.environ.get("TAVILY_API_KEY"))

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        key = os.environ.get("TAVILY_API_KEY")
        if not key:
            raise ProviderError("TAVILY_API_KEY is not configured")
        payload = {
            "query": query,
            "max_results": min(limit, 20),
            "search_depth": "advanced",
            "include_answer": False,
            "include_raw_content": False,
            "include_published_date": True,
        }
        if freshness in {"day", "week", "month", "year"}:
            payload["topic"] = "news"
            payload["time_range"] = freshness
        if domains:
            payload["include_domains"] = domains
        resp = await self.fetcher.fetch(
            "https://api.tavily.com/search",
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            data=json.dumps(payload).encode(),
            timeout_s=self.config.search.provider_timeout_s,
            validate=False,
        )
        if resp.status == 429:
            raise RateLimitedError("Tavily rate limit")
        if resp.status >= 400:
            raise ProviderError(f"Tavily HTTP {resp.status}: {resp.text[:200]}")
        data = json.loads(resp.text)
        results: list[SearchResult] = []
        for item in data.get("results", []):
            url = item.get("url")
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    snippet=str(item.get("content") or "")[:4000],
                    content=str(item.get("raw_content") or ""),
                    provider="tavily",
                    published=item.get("published_date"),
                    raw_score=float(item.get("score") or 0.0),
                )
            )
        return results[:limit]


class ExaProvider(BaseProvider):
    name = "exa"
    strengths = ("semantic", "research", "technical")
    cost = 0.8
    requires_key = True

    @property
    def available(self) -> bool:
        return bool(os.environ.get("EXA_API_KEY"))

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        key = os.environ.get("EXA_API_KEY")
        if not key:
            raise ProviderError("EXA_API_KEY is not configured")
        payload = {
            "query": query,
            "numResults": min(limit, 25),
            "type": "auto",
            "contents": {"text": {"maxCharacters": 2000}, "highlights": True},
        }
        if domains:
            payload["includeDomains"] = domains
        resp = await self.fetcher.fetch(
            "https://api.exa.ai/search",
            method="POST",
            headers={"Content-Type": "application/json", "x-api-key": key},
            data=json.dumps(payload).encode(),
            timeout_s=self.config.search.provider_timeout_s,
            validate=False,
        )
        if resp.status == 429:
            raise RateLimitedError("Exa rate limit")
        if resp.status >= 400:
            raise ProviderError(f"Exa HTTP {resp.status}: {resp.text[:200]}")
        data = json.loads(resp.text)
        results: list[SearchResult] = []
        for item in data.get("results", []):
            url = item.get("url")
            if not url:
                continue
            highlights = item.get("highlights") or []
            snippet = " ".join(highlights) if isinstance(highlights, list) and highlights else str(item.get("text") or "")[:1500]
            results.append(
                SearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    snippet=snippet[:4000],
                    content=str(item.get("text") or ""),
                    provider="exa",
                    published=item.get("publishedDate"),
                    raw_score=float(item.get("score") or 0.0),
                )
            )
        return results[:limit]


class FirecrawlProvider(BaseProvider):
    name = "firecrawl"
    strengths = ("general", "documentary", "technical")
    cost = 0.8
    requires_key = True

    @property
    def available(self) -> bool:
        return bool(os.environ.get("FIRECRAWL_API_KEY"))

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        key = os.environ.get("FIRECRAWL_API_KEY")
        if not key:
            raise ProviderError("FIRECRAWL_API_KEY is not configured")
        payload: dict[str, object] = {
            "query": query,
            "limit": min(limit, 20),
            "sources": ["web"],
        }
        if domains:
            payload["includeDomains"] = domains
        if freshness in {"day", "week", "month", "year"}:
            payload["tbs"] = {"day": "qdr:d", "week": "qdr:w", "month": "qdr:m", "year": "qdr:y"}[freshness]
        resp = await self.fetcher.fetch(
            "https://api.firecrawl.dev/v2/search",
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            data=json.dumps(payload).encode(),
            timeout_s=self.config.search.provider_timeout_s,
            validate=False,
        )
        if resp.status == 429:
            raise RateLimitedError("Firecrawl rate limit")
        if resp.status >= 400:
            raise ProviderError(f"Firecrawl HTTP {resp.status}: {resp.text[:200]}")
        data = json.loads(resp.text)
        body = data.get("data", data)
        if isinstance(body, dict):
            items = list(body.get("web") or []) + list(body.get("news") or [])
        elif isinstance(body, list):
            items = body
        else:
            items = []
        results: list[SearchResult] = []
        for item in items:
            url = item.get("url")
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    snippet=str(item.get("description") or item.get("markdown") or item.get("snippet") or "")[:4000],
                    content=str(item.get("markdown") or ""),
                    provider="firecrawl",
                    published=item.get("date") or item.get("publishedDate"),
                )
            )
        return results[:limit]


class BraveProvider(BaseProvider):
    name = "brave"
    strengths = ("general", "news")
    cost = 0.5
    requires_key = True

    @property
    def available(self) -> bool:
        return bool(os.environ.get("BRAVE_SEARCH_API_KEY") or os.environ.get("BRAVE_API_KEY"))

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        key = os.environ.get("BRAVE_SEARCH_API_KEY") or os.environ.get("BRAVE_API_KEY")
        if not key:
            raise ProviderError("BRAVE_SEARCH_API_KEY is not configured")
        from urllib.parse import quote_plus

        params = f"q={quote_plus(query)}&count={min(max(limit, 3), 20)}"
        if freshness in {"day", "week", "month", "year"}:
            params += f"&freshness=p{'d' if freshness == 'day' else 'w' if freshness == 'week' else 'm' if freshness == 'month' else 'y'}"
        resp = await self.fetcher.fetch(
            f"https://api.search.brave.com/res/v1/web/search?{params}",
            headers={"Accept": "application/json", "X-Subscription-Token": key},
            timeout_s=self.config.search.provider_timeout_s,
            validate=False,
        )
        if resp.status == 429:
            raise RateLimitedError("Brave rate limit")
        if resp.status >= 400:
            raise ProviderError(f"Brave HTTP {resp.status}: {resp.text[:200]}")
        data = json.loads(resp.text)
        results: list[SearchResult] = []
        for item in data.get("web", {}).get("results", []):
            url = item.get("url")
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    snippet=str(item.get("description") or "")[:3000],
                    provider="brave",
                    published=item.get("age"),
                )
            )
        return apply_domain_filter(results, domains)[:limit]
