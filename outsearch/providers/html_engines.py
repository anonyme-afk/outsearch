"""Free HTML search engines: DuckDuckGo, Bing, Ecosia.

These providers parse server-rendered search result pages. They use a realistic
browser User-Agent and degrade cleanly on challenge pages. The adaptive router
selects between them, and the retrieval engine rate-limits each engine.
"""

from __future__ import annotations

import base64
import re
from urllib.parse import parse_qs, quote_plus, unquote, urlsplit

from bs4 import BeautifulSoup

from ..errors import ProviderError, RateLimitedError
from ..models import SearchResult
from .base import BaseProvider, apply_domain_filter, relevance_guard

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,fr;q=0.8",
}
_FRESHNESS_DDG = {"day": "d", "week": "w", "month": "m", "year": "y"}
_FRESHNESS_BING = {"day": "ez1", "week": "ez2", "month": "ez3", "year": "ez5"}


def _is_challenge(text: str, status: int) -> bool:
    lower = text[:8000].lower()
    if status in {403, 429}:
        return True
    markers = ("anomaly-modal", "captcha", "unusual traffic", "verify you are human", "challenge-platform", "are you a robot")
    return any(marker in lower for marker in markers)


def _decode_ddg(href: str) -> str:
    href = href.strip()
    if href.startswith("//"):
        href = "https:" + href
    if "duckduckgo.com/l/" in href or href.startswith("/l/"):
        parsed = urlsplit(href)
        params = parse_qs(parsed.query)
        if params.get("uddg"):
            return unquote(params["uddg"][0])
    if href.startswith("/"):
        return "https://duckduckgo.com" + href
    return href


def _decode_bing(href: str) -> str:
    """Decode Bing /ck/a redirect URLs (base64 payload in ``u=a1...``)."""
    if not href:
        return ""
    if href.startswith("/"):
        href = "https://www.bing.com" + href
    if "bing.com/ck/a" not in href:
        return href
    try:
        params = parse_qs(urlsplit(href).query)
        raw = (params.get("u") or [""])[0]
        if raw.startswith("a1"):
            raw = raw[2:]
        raw += "=" * (-len(raw) % 4)
        decoded = base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8", errors="ignore")
        if decoded.startswith(("http://", "https://")):
            return decoded
    except Exception:
        pass
    return href


def parse_duckduckgo(html: str, *, limit: int = 10) -> list[SearchResult]:
    soup = BeautifulSoup(html, "lxml")
    results: list[SearchResult] = []
    seen: set[str] = set()
    for block in soup.select("div.result.results_links, div.result.results_links_deep, div.web-result"):
        anchor = block.select_one("a.result__a")
        if anchor is None:
            continue
        url = _decode_ddg(str(anchor.get("href", "")))
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        snippet_node = block.select_one(".result__snippet")
        snippet = " ".join(snippet_node.get_text(" ", strip=True).split()) if snippet_node else ""
        seen.add(url)
        results.append(
            SearchResult(
                title=" ".join(anchor.get_text(" ", strip=True).split()) or url,
                url=url,
                snippet=snippet,
                provider="duckduckgo",
            )
        )
        if len(results) >= limit:
            break
    if not results:
        # Lite layout
        for anchor in soup.select("a.result-link"):
            url = _decode_ddg(str(anchor.get("href", "")))
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            row = anchor.find_parent("tr")
            snippet = ""
            if row is not None:
                nxt = row.find_next_sibling("tr")
                if nxt is not None:
                    cell = nxt.select_one("td.result-snippet")
                    if cell is not None:
                        snippet = " ".join(cell.get_text(" ", strip=True).split())
            seen.add(url)
            results.append(
                SearchResult(
                    title=" ".join(anchor.get_text(" ", strip=True).split()) or url,
                    url=url,
                    snippet=snippet,
                    provider="duckduckgo",
                )
            )
            if len(results) >= limit:
                break
    return results


def parse_bing(html: str, *, limit: int = 10) -> list[SearchResult]:
    soup = BeautifulSoup(html, "lxml")
    results: list[SearchResult] = []
    seen: set[str] = set()
    for block in soup.select("li.b_algo"):
        anchor = block.select_one("h2 a") or block.select_one("a[href^='http']")
        if anchor is None:
            continue
        url = _decode_bing(str(anchor.get("href", "")))
        if not url.startswith(("http://", "https://")) or url in seen or "bing.com" in url:
            continue
        caption = block.select_one(".b_caption p") or block.select_one("p")
        snippet = " ".join(caption.get_text(" ", strip=True).split()) if caption else ""
        seen.add(url)
        results.append(
            SearchResult(
                title=" ".join(anchor.get_text(" ", strip=True).split()) or url,
                url=url,
                snippet=snippet,
                provider="bing",
            )
        )
        if len(results) >= limit:
            break
    return results


def parse_ecosia(html: str, *, limit: int = 10) -> list[SearchResult]:
    soup = BeautifulSoup(html, "lxml")
    results: list[SearchResult] = []
    seen: set[str] = set()
    blocks = soup.select("article[data-test-id='organic-result'], article.result.web-result, article.result")
    for block in blocks:
        anchor = block.select_one("a.result__link") or block.select_one("h2 a, h3 a, a[href^='http']")
        if anchor is None:
            continue
        url = str(anchor.get("href", "")).strip()
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        heading = block.select_one("h2.result-title__heading, h2, h3")
        title = " ".join((heading or anchor).get_text(" ", strip=True).split())
        desc = block.select_one("p.web-result__description, .result__description, p")
        snippet = " ".join(desc.get_text(" ", strip=True).split()) if desc else ""
        seen.add(url)
        results.append(
            SearchResult(
                title=title or url,
                url=url,
                snippet=snippet,
                provider="ecosia",
            )
        )
        if len(results) >= limit:
            break
    return results


class DuckDuckGoProvider(BaseProvider):
    name = "duckduckgo"
    strengths = ("general", "factual", "news", "technical", "documentary")
    cost = 0.0

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        if not self.config.search.ddg_enabled:
            raise ProviderError("DuckDuckGo provider is disabled")
        params = {"q": query}
        if freshness in _FRESHNESS_DDG:
            params["df"] = _FRESHNESS_DDG[freshness]
        headers = {**_HEADERS, "Referer": "https://duckduckgo.com/"}
        # 1) HTML POST endpoint.
        try:
            resp = await self.fetcher.fetch(
                "https://html.duckduckgo.com/html/",
                method="POST",
                headers={**headers, "Content-Type": "application/x-www-form-urlencoded"},
                data=params,
                timeout_s=self.config.search.provider_timeout_s,
                max_bytes=3_000_000,
            )
            if not _is_challenge(resp.text, resp.status):
                parsed = parse_duckduckgo(resp.text, limit=max(limit, 10))
                if parsed:
                    return relevance_guard(query, apply_domain_filter(parsed, domains))[:limit]
        except Exception:
            pass
        # 2) Lite GET endpoint.
        try:
            qs = "&".join(f"{k}={quote_plus(str(v))}" for k, v in params.items())
            resp = await self.fetcher.fetch(
                f"https://lite.duckduckgo.com/lite/?{qs}",
                headers=headers,
                timeout_s=self.config.search.provider_timeout_s,
                max_bytes=3_000_000,
            )
            if not _is_challenge(resp.text, resp.status):
                parsed = parse_duckduckgo(resp.text, limit=max(limit, 10))
                if parsed:
                    return relevance_guard(query, apply_domain_filter(parsed, domains))[:limit]
        except Exception:
            pass
        raise RateLimitedError("DuckDuckGo returned a challenge or no parseable results")


class BingProvider(BaseProvider):
    name = "bing"
    strengths = ("general", "factual", "news", "technical", "documentary", "company", "product")
    cost = 0.0

    @property
    def available(self) -> bool:
        return bool(self.config.search.bing_enabled)

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        params = {"q": query, "count": str(min(max(limit, 10), 30))}
        if freshness in _FRESHNESS_BING:
            params["filters"] = f"ex1%3a%22ez5_{_FRESHNESS_BING[freshness]}_1%22"
        qs = "&".join(f"{k}={quote_plus(str(v))}" for k, v in params.items())
        resp = await self.fetcher.fetch(
            f"https://www.bing.com/search?{qs}",
            headers=_HEADERS,
            timeout_s=self.config.search.provider_timeout_s,
            max_bytes=3_000_000,
        )
        if _is_challenge(resp.text, resp.status):
            raise RateLimitedError("Bing returned a challenge")
        parsed = parse_bing(resp.text, limit=max(limit, 10))
        if not parsed:
            raise ProviderError("Bing returned no parseable results")
        relevant = relevance_guard(query, apply_domain_filter(parsed, domains))
        if not relevant:
            raise ProviderError("Bing returned only off-topic results")
        return relevant[:limit]


class EcosiaProvider(BaseProvider):
    name = "ecosia"
    strengths = ("general", "factual", "news", "technical", "documentary", "company", "product")
    cost = 0.0

    @property
    def available(self) -> bool:
        return bool(self.config.search.ecosia_enabled)

    async def _search(self, query: str, *, limit: int, freshness: str, domains: list[str]) -> list[SearchResult]:
        qs = f"q={quote_plus(query)}"
        if freshness in _FRESHNESS_DDG:
            qs += f"&freshness={_FRESHNESS_DDG[freshness]}"
        resp = await self.fetcher.fetch(
            f"https://www.ecosia.org/search?{qs}",
            headers=_HEADERS,
            timeout_s=self.config.search.provider_timeout_s,
            max_bytes=4_000_000,
        )
        if _is_challenge(resp.text, resp.status):
            raise RateLimitedError("Ecosia returned a challenge")
        parsed = parse_ecosia(resp.text, limit=max(limit, 10))
        if not parsed:
            raise ProviderError("Ecosia returned no parseable results")
        relevant = relevance_guard(query, apply_domain_filter(parsed, domains))
        if not relevant:
            raise ProviderError("Ecosia returned only off-topic results")
        return relevant[:limit]
