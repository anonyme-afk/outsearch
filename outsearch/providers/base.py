"""Provider interface and shared helpers."""

from __future__ import annotations

import abc
import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from ..config import Config
from ..errors import ProviderError, RateLimitedError, TimeoutError_
from ..fetch import Fetcher
from ..models import SearchResult


@dataclass(slots=True)
class ProviderResponse:
    provider: str
    results: list[SearchResult] = field(default_factory=list)
    latency_ms: float = 0.0
    error: str | None = None
    error_code: str | None = None
    degraded: bool = False


class BaseProvider(abc.ABC):
    name: str = "base"
    #: intent tags this provider is especially useful for
    strengths: tuple[str, ...] = ()
    #: estimated relative cost in [0, 1]; 0 = free local/network, 1 = paid API
    cost: float = 0.0
    requires_key: bool = False

    def __init__(self, config: Config, fetcher: Fetcher) -> None:
        self.config = config
        self.fetcher = fetcher

    @property
    def available(self) -> bool:
        return True

    @abc.abstractmethod
    async def _search(
        self, query: str, *, limit: int, freshness: str, domains: list[str]
    ) -> list[SearchResult]:
        raise NotImplementedError

    async def search(
        self, query: str, *, limit: int = 10, freshness: str = "any", domains: list[str] | None = None
    ) -> ProviderResponse:
        started = time.perf_counter()
        try:
            results = await asyncio.wait_for(
                self._search(query, limit=limit, freshness=freshness, domains=domains or []),
                timeout=self.config.search.provider_timeout_s,
            )
            elapsed = (time.perf_counter() - started) * 1000
            return ProviderResponse(provider=self.name, results=results[: max(limit, 1)], latency_ms=elapsed)
        except asyncio.TimeoutError:
            return ProviderResponse(
                provider=self.name,
                latency_ms=(time.perf_counter() - started) * 1000,
                error=f"{self.name} timed out",
                error_code="timeout",
                degraded=True,
            )
        except RateLimitedError as exc:
            return ProviderResponse(
                provider=self.name,
                latency_ms=(time.perf_counter() - started) * 1000,
                error=exc.message,
                error_code=exc.code,
                degraded=True,
            )
        except (ProviderError, TimeoutError_) as exc:
            return ProviderResponse(
                provider=self.name,
                latency_ms=(time.perf_counter() - started) * 1000,
                error=exc.message,
                error_code=exc.code,
                degraded=True,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # defensive: providers must never break the orchestrator
            return ProviderResponse(
                provider=self.name,
                latency_ms=(time.perf_counter() - started) * 1000,
                error=f"{self.name} failed: {exc}",
                error_code="provider_error",
                degraded=True,
            )


def relevance_guard(query: str, results: list[SearchResult], *, min_overlap_ratio: float = 0.12) -> list[SearchResult]:
    """Reject provider results that share almost no vocabulary with the query.

    Some HTML endpoints occasionally return unrelated placeholder pages when
    they detect automation. This guard is deliberately lenient (semantic
    matches often share few exact terms) but catches completely off-topic
    responses such as dictionary definitions of a single generic word.
    """
    if not results:
        return results
    from ..ranking.bm25 import tokenize

    q_tokens = set(tokenize(query))
    if not q_tokens:
        return results
    kept: list[SearchResult] = []
    for result in results:
        doc_tokens = set(tokenize(f"{result.title} {result.snippet} {result.url}"))
        if not doc_tokens:
            continue
        overlap = len(q_tokens & doc_tokens) / len(q_tokens)
        if overlap >= min_overlap_ratio:
            kept.append(result)
    # If the guard rejects everything, the provider response was likely poisoned;
    # returning nothing lets the router fall through to healthier providers.
    return kept


def apply_domain_filter(results: list[SearchResult], domains: list[str]) -> list[SearchResult]:
    if not domains:
        return results
    allowed = [d.lower().lstrip(".") for d in domains if d.strip()]
    filtered = []
    for result in results:
        host = result.domain.lower()
        if any(host == d or host.endswith("." + d) for d in allowed):
            filtered.append(result)
    return filtered


def parse_retry_after(value: str | None) -> float:
    try:
        return min(float(value), 10.0) if value else 0.0
    except ValueError:
        return 0.0


def coerce_result(data: dict[str, Any], *, provider: str) -> SearchResult | None:
    url = str(data.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return None
    return SearchResult(
        title=str(data.get("title") or url)[:500],
        url=url,
        snippet=str(data.get("snippet") or data.get("content") or "")[:4000],
        content=str(data.get("content") or ""),
        provider=provider,
        published=data.get("published"),
        raw_score=float(data.get("score") or 0.0),
        metadata=dict(data.get("metadata") or {}),
    )
