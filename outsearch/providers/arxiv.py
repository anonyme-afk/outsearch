"""arXiv API provider for scientific and technical literature (no key)."""

from __future__ import annotations

from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from ..errors import ProviderError
from ..models import SearchResult
from .base import BaseProvider, apply_domain_filter

_API = "https://export.arxiv.org/api/query"


class ArxivProvider(BaseProvider):
    name = "arxiv"
    strengths = ("scientific", "technical")
    cost = 0.0

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        if not self.config.search.arxiv_enabled:
            raise ProviderError("arXiv provider is disabled")
        url = f"{_API}?search_query=all:{quote_plus(query)}&start=0&max_results={min(max(limit, 3), 20)}&sortBy=relevance"
        try:
            resp = await self.fetcher.fetch(
                url,
                headers={"Accept": "application/atom+xml", "User-Agent": self.config.fetch.user_agent},
                timeout_s=self.config.search.provider_timeout_s,
                max_bytes=3_000_000,
            )
            soup = BeautifulSoup(resp.text, "xml")
        except Exception as exc:
            raise ProviderError(f"arXiv API failed: {exc}") from exc
        results: list[SearchResult] = []
        for entry in soup.find_all("entry"):
            link = entry.find("id")
            title = entry.find("title")
            summary = entry.find("summary")
            published = entry.find("published")
            authors = [a.find("name").get_text(strip=True) for a in entry.find_all("author") if a.find("name")]
            if not link:
                continue
            results.append(
                SearchResult(
                    title=" ".join(title.get_text(" ", strip=True).split()) if title else "arXiv paper",
                    url=link.get_text(strip=True),
                    snippet=" ".join(summary.get_text(" ", strip=True).split()) if summary else "",
                    provider="arxiv",
                    published=published.get_text(strip=True) if published else None,
                    metadata={"authors": authors[:10]},
                )
            )
        return apply_domain_filter(results, domains)[:limit]
