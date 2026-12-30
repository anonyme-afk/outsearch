"""Provider registry: free providers always; commercial adapters only when keyed."""

from __future__ import annotations

from ..config import Config
from ..fetch import Fetcher
from .arxiv import ArxivProvider
from .base import BaseProvider
from .commercial import BraveProvider, ExaProvider, FirecrawlProvider, TavilyProvider
from .github import GitHubProvider
from .hackernews import HackerNewsProvider
from .html_engines import BingProvider, DuckDuckGoProvider, EcosiaProvider
from .searxng import SearXNGProvider
from .stackexchange import StackExchangeProvider
from .wikipedia import WikipediaProvider

_FREE = [
    DuckDuckGoProvider,
    BingProvider,
    EcosiaProvider,
    WikipediaProvider,
    GitHubProvider,
    ArxivProvider,
    StackExchangeProvider,
    HackerNewsProvider,
    SearXNGProvider,
]
_COMMERCIAL = [TavilyProvider, ExaProvider, FirecrawlProvider, BraveProvider]


def build_providers(config: Config, fetcher: Fetcher, *, include_commercial: bool = True) -> dict[str, BaseProvider]:
    providers: dict[str, BaseProvider] = {}
    for cls in _FREE:
        provider = cls(config, fetcher)
        if provider.available:
            providers[provider.name] = provider
    if include_commercial and config.search.optional_commercial:
        for cls in _COMMERCIAL:
            provider = cls(config, fetcher)
            if provider.available:
                providers[provider.name] = provider
    return providers
