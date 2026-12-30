"""Stable data contracts shared by every engine layer and the MCP surface."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit, urlunsplit

try:
    from pydantic import BaseModel, Field
except Exception:  # pragma: no cover
    BaseModel = object  # type: ignore[assignment]
    def Field(**kwargs: Any):  # type: ignore[misc]
        return None


class SearchIntent(StrEnum):
    FACTUAL = "factual"
    NEWS = "news"
    SCIENTIFIC = "scientific"
    TECHNICAL = "technical"
    DOCUMENTARY = "documentary"
    COMPANY = "company"
    PRODUCT = "product"
    SEMANTIC = "semantic"
    DEEP = "deep"
    PRIVATE = "private"
    NAVIGATIONAL = "navigational"


class Freshness(StrEnum):
    ANY = "any"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


class ExtractionMethod(StrEnum):
    TRAFILATURA = "trafilatura"
    READABILITY = "readability"
    HTML_FALLBACK = "html_fallback"
    PLAYWRIGHT = "playwright"
    PDF = "pdf"
    JSON = "json"
    PLAIN = "plain"


def canonical_url(url: str) -> str:
    """Canonicalise an HTTP(S) URL for deduplication."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    scheme = parts.scheme.lower() or "https"
    netloc = parts.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = parts.path.rstrip("/") or "/"
    # Remove common tracking parameters, preserve meaningful query params.
    drop_prefixes = ("utm_", "fbclid", "gclid", "mc_cid", "mc_eid", "ref_", "spm")
    kept: list[str] = []
    if parts.query:
        for pair in parts.query.split("&"):
            key = pair.split("=", 1)[0].lower()
            if key.startswith(drop_prefixes) or key in {"ref", "source", "via"}:
                continue
            kept.append(pair)
    query = "&".join(sorted(kept))
    return urlunsplit((scheme, netloc, path, query, ""))


def domain_of(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def content_fingerprint(text: str) -> str:
    normalized = " ".join(text.lower().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class SearchResult:
    title: str
    url: str
    snippet: str = ""
    content: str = ""
    domain: str = ""
    provider: str = ""
    published: str | None = None
    retrieved_at: float = field(default_factory=time.time)
    score: float = 0.0
    raw_score: float = 0.0
    signals: dict[str, float] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    fingerprint: str = ""

    def __post_init__(self) -> None:
        if not self.domain:
            self.domain = domain_of(self.url)
        if not self.content and self.snippet:
            self.content = self.snippet
        if not self.fingerprint:
            self.fingerprint = content_fingerprint(f"{self.title} {self.snippet}")

    def to_dict(self, include_content: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "title": self.title,
            "url": self.url,
            "domain": self.domain,
            "snippet": self.snippet,
            "provider": self.provider,
            "published": self.published,
            "retrieved_at": self.retrieved_at,
            "score": round(self.score, 4),
            "signals": {k: round(v, 4) for k, v in self.signals.items()},
        }
        if include_content:
            data["content"] = self.content
        if self.metadata:
            data["metadata"] = self.metadata
        return data


@dataclass(slots=True)
class ExtractedPage:
    url: str
    final_url: str
    title: str = ""
    markdown: str = ""
    text: str = ""
    html: str = ""
    method: str = ""
    status_code: int = 0
    content_type: str = ""
    language: str | None = None
    published: str | None = None
    author: str | None = None
    links: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0
    truncated: bool = False

    @property
    def domain(self) -> str:
        return domain_of(self.final_url or self.url)

    def to_dict(self, include_html: bool = False) -> dict[str, Any]:
        data = {
            "url": self.url,
            "final_url": self.final_url,
            "domain": self.domain,
            "title": self.title,
            "markdown": self.markdown,
            "text": self.text,
            "method": self.method,
            "status_code": self.status_code,
            "content_type": self.content_type,
            "language": self.language,
            "published": self.published,
            "author": self.author,
            "links": self.links,
            "metadata": self.metadata,
            "warnings": self.warnings,
            "elapsed_ms": round(self.elapsed_ms, 1),
            "truncated": self.truncated,
        }
        if include_html:
            data["html"] = self.html
        return data


@dataclass(slots=True)
class Evidence:
    claim_or_excerpt: str
    url: str
    domain: str
    provider: str = ""
    published: str | None = None
    retrieved_at: float = field(default_factory=time.time)
    independent_group: str = ""
    confidence_note: str = "unverified"


@dataclass(slots=True)
class ResearchReport:
    question: str
    sub_queries: list[str]
    findings: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    contradictions: list[dict[str, Any]]
    gaps: list[str]
    synthesis: str
    stats: dict[str, Any]
    generated_at: float = field(default_factory=time.time)
    limitations: list[str] = field(default_factory=list)


# Pydantic models used by the MCP layer for strict, discoverable schemas.
if BaseModel is not object:

    class SearchInput(BaseModel):
        query: str = Field(..., min_length=1, max_length=2000, description="Natural-language search query.")
        limit: int = Field(10, ge=1, le=50, description="Maximum number of results.")
        freshness: str = Field("any", description="any|day|week|month|year")
        domains: list[str] = Field(default_factory=list, description="Optional domain allow-list.")
        include_content: bool = Field(False, description="Fetch and include extracted page content.")

    class ExtractInput(BaseModel):
        url: str = Field(..., min_length=8, max_length=4096)
        render_js: bool = Field(False, description="Use a headless browser if static extraction is insufficient.")
        include_links: bool = Field(True)
        max_chars: int = Field(20000, ge=500, le=200000)

    class CrawlInput(BaseModel):
        url: str = Field(..., min_length=8, max_length=4096)
        max_pages: int = Field(10, ge=1, le=200)
        max_depth: int = Field(2, ge=0, le=6)
        include_patterns: list[str] = Field(default_factory=list)
        exclude_patterns: list[str] = Field(default_factory=list)
        same_domain_only: bool = Field(True)

    class ResearchInput(BaseModel):
        question: str = Field(..., min_length=3, max_length=4000)
        max_subqueries: int = Field(5, ge=1, le=10)
        max_sources: int = Field(8, ge=3, le=20)
        time_budget_s: float = Field(60.0, ge=10, le=300)
