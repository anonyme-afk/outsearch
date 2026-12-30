"""Configuration loading.

Configuration comes from environment variables (prefix ``OUTSEARCH_``) and an
optional YAML file. Environment variables win. No commercial API key is required
for the default provider set.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

try:  # PyYAML is a declared dependency, keep a soft fallback for minimal installs.
    import yaml
except Exception:  # pragma: no cover
    yaml = None


def _env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(f"OUTSEARCH_{name}", default)


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    try:
        return int(raw) if raw is not None else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    try:
        return float(raw) if raw is not None else default
    except ValueError:
        return default


@dataclass(slots=True)
class ProviderConfig:
    """Per-provider knobs; keys are read lazily from the environment."""

    enabled: bool = True
    timeout_s: float = 12.0
    max_results: int = 10


_DOTENV_LOADED = False


def _load_dotenv() -> None:
    """Load a local ``.env`` once (never overriding real environment variables).

    This lets users put ``GITHUB_TOKEN=...`` or ``OUTSEARCH_*`` settings in a
    git-ignored ``.env`` file without exporting them in every shell.
    """
    global _DOTENV_LOADED
    if _DOTENV_LOADED:
        return
    _DOTENV_LOADED = True
    candidates = [Path(".env"), Path(__file__).resolve().parents[1] / ".env"]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            for raw_line in candidate.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
            return
        except Exception:
            continue



@dataclass(slots=True, frozen=True)
class SearchProfile:
    """Latency/quality budget for a whole search request."""

    name: str
    total_budget_s: float
    discovery_budget_s: float
    extraction_budget_s: float
    max_sources: int
    expand: bool
    early_return_results: int


@dataclass(slots=True)
class SearchConfig:
    default_limit: int = 10
    max_limit: int = 50
    provider_timeout_s: float = 12.0
    total_timeout_s: float = 25.0
    max_concurrency: int = 8
    retries: int = 1
    backoff_base_s: float = 0.4
    searx_url: str | None = None
    ddg_enabled: bool = True
    bing_enabled: bool = False  # Bing HTML endpoint served poisoned/irrelevant results in tests.
    ecosia_enabled: bool = True
    wikipedia_enabled: bool = True
    github_enabled: bool = True
    arxiv_enabled: bool = True
    stackexchange_enabled: bool = True
    hackernews_enabled: bool = True
    optional_commercial: bool = True
    mode: str = "balanced"
    early_return_results: int = 8
    early_return_min_score: float = 0.18
    hedge_grace_s: float = 1.0
    searx_urls: tuple[str, ...] = ()
    searx_categories: str = "general"
    searx_language: str = ""
    breaker_failures: int = 3
    breaker_cooldowns: tuple[int, ...] = (30, 90, 300)

    def profile(self) -> SearchProfile:
        """Return the latency budget for the configured mode."""
        mode = (self.mode or "balanced").strip().lower()
        if mode == "fast":
            return SearchProfile("fast", total_budget_s=2.5, discovery_budget_s=1.8, extraction_budget_s=0.6, max_sources=3, expand=False, early_return_results=min(self.early_return_results, 6))
        if mode == "deep":
            return SearchProfile("deep", total_budget_s=25.0, discovery_budget_s=15.0, extraction_budget_s=8.0, max_sources=8, expand=True, early_return_results=0)
        return SearchProfile("balanced", total_budget_s=8.0, discovery_budget_s=5.0, extraction_budget_s=2.5, max_sources=5, expand=True, early_return_results=self.early_return_results)


@dataclass(slots=True)
class FetchConfig:
    timeout_s: float = 20.0
    max_bytes: int = 8 * 1024 * 1024
    max_redirects: int = 5
    user_agent: str = (
        "Mozilla/5.0 (compatible; outsearch/0.1; +https://github.com/anonyme-afk/outsearch) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"
    )
    allow_private_networks: bool = False
    allowed_private_hosts: tuple[str, ...] = ()
    respect_robots: bool = True
    cache_ttl_s: int = 300
    cache_max_entries: int = 512
    render_js: bool = False
    playwright_timeout_ms: int = 20000
    cache_db: str = ".outsearch_cache/pages.sqlite3"
    cache_disk_ttl_s: int = 86400
    cache_stale_ttl_s: int = 604800
    stale_while_revalidate: bool = True


@dataclass(slots=True)
class CrawlConfig:
    max_pages: int = 20
    max_depth: int = 2
    per_domain_concurrency: int = 3
    global_concurrency: int = 8
    request_delay_s: float = 0.5
    max_bytes_per_page: int = 3 * 1024 * 1024
    same_domain_only: bool = True
    include_patterns: tuple[str, ...] = ()
    exclude_patterns: tuple[str, ...] = ()
    state_dir: str = ".outsearch_state"


@dataclass(slots=True)
class RankingConfig:
    bm25_k1: float = 1.2
    bm25_b: float = 0.75
    rrf_k: int = 60
    w_bm25: float = 0.42
    w_dense: float = 0.28
    w_freshness: float = 0.12
    w_source: float = 0.10
    w_diversity: float = 0.08
    dense_dimensions: int = 512
    dedup_similarity: float = 0.88


@dataclass(slots=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    bearer_token: str | None = None
    allow_origins: tuple[str, ...] = ()
    transport: str = "stdio"


@dataclass(slots=True)
class PrivateConfig:
    data_dir: str = ".outsearch_private"
    max_chunk_chars: int = 1800
    chunk_overlap: int = 200
    allowed_roots: tuple[str, ...] = ()
    max_document_bytes: int = 20 * 1024 * 1024


@dataclass(slots=True)
class Config:
    search: SearchConfig = field(default_factory=SearchConfig)
    fetch: FetchConfig = field(default_factory=FetchConfig)
    crawl: CrawlConfig = field(default_factory=CrawlConfig)
    ranking: RankingConfig = field(default_factory=RankingConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    private: PrivateConfig = field(default_factory=PrivateConfig)
    config_file: str | None = None

    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> Config:
        _load_dotenv()
        cfg = cls()
        candidate = path or _env("CONFIG")
        if candidate and Path(candidate).is_file() and yaml is not None:
            with open(candidate, encoding="utf-8") as fh:
                raw = yaml.safe_load(fh) or {}
            cfg._merge(raw)
            cfg.config_file = str(candidate)
        cfg._apply_env()
        return cfg

    def _merge(self, raw: dict[str, Any]) -> None:
        for section_name in ("search", "fetch", "crawl", "ranking", "server", "private"):
            values = raw.get(section_name)
            if not isinstance(values, dict):
                continue
            section = getattr(self, section_name)
            valid = {f.name for f in fields(section)}
            for key, value in values.items():
                if key in valid:
                    setattr(section, key, value)

    def _apply_env(self) -> None:
        s = self.search
        s.default_limit = _env_int("DEFAULT_LIMIT", s.default_limit)
        s.max_limit = _env_int("MAX_LIMIT", s.max_limit)
        s.provider_timeout_s = _env_float("PROVIDER_TIMEOUT", s.provider_timeout_s)
        s.total_timeout_s = _env_float("TOTAL_TIMEOUT", s.total_timeout_s)
        s.max_concurrency = _env_int("MAX_CONCURRENCY", s.max_concurrency)
        s.searx_url = _env("SEARX_URL", s.searx_url)
        s.mode = (_env("MODE", s.mode) or s.mode).strip().lower()
        s.early_return_results = _env_int("EARLY_RETURN_RESULTS", s.early_return_results)
        s.hedge_grace_s = _env_float("HEDGE_GRACE", s.hedge_grace_s)
        searx_urls = _env("SEARX_URLS")
        if searx_urls:
            s.searx_urls = tuple(u.strip().rstrip("/") for u in searx_urls.split(",") if u.strip())
        elif s.searx_url and not s.searx_urls:
            s.searx_urls = (s.searx_url.rstrip("/"),)
        s.searx_categories = _env("SEARX_CATEGORIES", s.searx_categories) or s.searx_categories
        s.searx_language = _env("SEARX_LANGUAGE", s.searx_language) or ""
        s.breaker_failures = _env_int("BREAKER_FAILURES", s.breaker_failures)
        s.ddg_enabled = _env_bool("DDG_ENABLED", s.ddg_enabled)
        s.bing_enabled = _env_bool("BING_ENABLED", s.bing_enabled)
        s.ecosia_enabled = _env_bool("ECOSIA_ENABLED", s.ecosia_enabled)

        f = self.fetch
        f.timeout_s = _env_float("FETCH_TIMEOUT", f.timeout_s)
        f.max_bytes = _env_int("FETCH_MAX_BYTES", f.max_bytes)
        f.allow_private_networks = _env_bool("ALLOW_PRIVATE_NETWORKS", f.allow_private_networks)
        f.cache_ttl_s = _env_int("CACHE_TTL", f.cache_ttl_s)
        f.render_js = _env_bool("RENDER_JS", f.render_js)
        f.cache_db = _env("CACHE_DB", f.cache_db) or f.cache_db
        f.cache_disk_ttl_s = _env_int("CACHE_DISK_TTL", f.cache_disk_ttl_s)
        f.cache_stale_ttl_s = _env_int("CACHE_STALE_TTL", f.cache_stale_ttl_s)
        f.stale_while_revalidate = _env_bool("SWR", f.stale_while_revalidate)
        allowed = _env("ALLOWED_PRIVATE_HOSTS")
        if allowed:
            f.allowed_private_hosts = tuple(h.strip() for h in allowed.split(",") if h.strip())

        c = self.crawl
        c.max_pages = _env_int("CRAWL_MAX_PAGES", c.max_pages)
        c.max_depth = _env_int("CRAWL_MAX_DEPTH", c.max_depth)
        c.request_delay_s = _env_float("CRAWL_DELAY", c.request_delay_s)
        c.state_dir = _env("CRAWL_STATE_DIR", c.state_dir) or c.state_dir

        sv = self.server
        sv.host = _env("HOST", sv.host) or sv.host
        sv.port = _env_int("PORT", sv.port)
        sv.bearer_token = _env("BEARER_TOKEN", sv.bearer_token)
        sv.transport = _env("TRANSPORT", sv.transport) or sv.transport

        p = self.private
        p.data_dir = _env("PRIVATE_DIR", p.data_dir) or p.data_dir
        roots = _env("PRIVATE_ROOTS")
        if roots:
            p.allowed_roots = tuple(r.strip() for r in roots.split(os.pathsep) if r.strip())

    def provider_keys(self) -> dict[str, str | None]:
        """Commercial keys are optional and never required for core operation."""
        return {
            "tavily": os.environ.get("TAVILY_API_KEY") or None,
            "exa": os.environ.get("EXA_API_KEY") or None,
            "firecrawl": os.environ.get("FIRECRAWL_API_KEY") or None,
            "brave": os.environ.get("BRAVE_SEARCH_API_KEY") or os.environ.get("BRAVE_API_KEY") or None,
        }


DEFAULT_CONFIG = Config()


def get_config(path: str | os.PathLike[str] | None = None) -> Config:
    return Config.load(path)
