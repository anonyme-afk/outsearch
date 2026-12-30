"""Wikipedia search provider using the public MediaWiki API (no key)."""

from __future__ import annotations

import json
from urllib.parse import quote_plus

from ..errors import ProviderError
from ..models import SearchResult
from .base import BaseProvider, apply_domain_filter, relevance_guard

_API = "https://{lang}.wikipedia.org/w/api.php"


class WikipediaProvider(BaseProvider):
    name = "wikipedia"
    strengths = ("factual", "documentary", "company")
    cost = 0.0

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        if not self.config.search.wikipedia_enabled:
            raise ProviderError("Wikipedia provider is disabled")
        # Choose language from query hints; default English, fall back to French if configured.
        lang = "en"
        lower = query.lower()
        if any(word in lower for word in ("wikipédia", "wikipedia fr", "en français")):
            lang = "fr"
        url = (
            f"{_API.format(lang=lang)}?action=query&list=search&format=json&utf8=1"
            f"&srlimit={min(max(limit, 3), 20)}&srprop=snippet|timestamp&srsearch={quote_plus(query)}"
        )
        try:
            resp = await self.fetcher.fetch(
                url,
                headers={"Accept": "application/json", "User-Agent": self.config.fetch.user_agent},
                timeout_s=self.config.search.provider_timeout_s,
                max_bytes=1_500_000,
            )
            data = json.loads(resp.text)
        except Exception as exc:
            raise ProviderError(f"Wikipedia API failed: {exc}") from exc
        hits = data.get("query", {}).get("search", [])
        results: list[SearchResult] = []
        for hit in hits:
            title = str(hit.get("title", "")).strip()
            if not title:
                continue
            page_url = f"https://{lang}.wikipedia.org/wiki/{quote_plus(title.replace(' ', '_'))}"
            snippet = _strip_html(str(hit.get("snippet", "")))
            results.append(
                SearchResult(
                    title=title,
                    url=page_url,
                    snippet=snippet,
                    provider="wikipedia",
                    published=hit.get("timestamp"),
                    metadata={"language": lang},
                )
            )
        relevant = relevance_guard(query, apply_domain_filter(results, domains))
        if not relevant:
            raise ProviderError("Wikipedia returned only off-topic results")
        return relevant[:limit]


def _strip_html(text: str) -> str:
    import re

    return " ".join(re.sub(r"<[^>]+>", "", text).split())
