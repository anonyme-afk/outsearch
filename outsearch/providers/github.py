"""GitHub repository search provider (public API; optional token for higher limits)."""

from __future__ import annotations

import json
import os
from urllib.parse import quote_plus

from ..errors import ProviderError, RateLimitedError
from ..models import SearchResult
from .base import BaseProvider, apply_domain_filter


class GitHubProvider(BaseProvider):
    name = "github"
    strengths = ("technical", "documentary")
    cost = 0.0

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        if not self.config.search.github_enabled:
            raise ProviderError("GitHub provider is disabled")
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": self.config.fetch.user_agent,
            "X-GitHub-Api-Version": "2022-11-28",
        }
        token = os.environ.get("GITHUB_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        url = (
            "https://api.github.com/search/repositories?q="
            f"{quote_plus(query)}&per_page={min(max(limit, 3), 30)}&sort=stars&order=desc"
        )
        try:
            resp = await self.fetcher.fetch(url, headers=headers, timeout_s=self.config.search.provider_timeout_s, max_bytes=2_000_000)
            if resp.status == 403 and resp.headers.get("x-ratelimit-remaining") == "0":
                raise RateLimitedError("GitHub API rate limit exhausted")
            data = json.loads(resp.text)
        except RateLimitedError:
            raise
        except Exception as exc:
            raise ProviderError(f"GitHub API failed: {exc}") from exc
        results: list[SearchResult] = []
        for item in data.get("items", []):
            html_url = item.get("html_url")
            if not html_url:
                continue
            description = item.get("description") or ""
            stars = item.get("stargazers_count", 0)
            results.append(
                SearchResult(
                    title=f"{item.get('full_name', html_url)} — {description}"[:400],
                    url=html_url,
                    snippet=f"{description} ⭐ {stars} · {item.get('language') or 'n/a'} · updated {item.get('updated_at', '')}"[:1000],
                    provider="github",
                    published=item.get("pushed_at") or item.get("updated_at"),
                    metadata={"stars": stars, "language": item.get("language"), "topics": item.get("topics", [])},
                )
            )
        return apply_domain_filter(results, domains)[:limit]
