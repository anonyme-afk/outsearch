"""Intelligent crawler with prioritisation, limits, dedup, similarity and resume."""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import heapq
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..config import Config
from ..errors import SecurityError
from ..extraction.extractor import Extractor, ExtractorOptions, markdown_to_text
from ..fetch import Fetcher
from ..models import ExtractedPage, canonical_url, content_fingerprint, domain_of
from ..ranking.dedup import _similarity
from ..ranking.source_quality import url_depth
from ..security.ssrf import SSRFGuard
from .robots import RobotsPolicy
from .sitemap import discover_sitemaps


@dataclass(slots=True)
class CrawlTask:
    url: str
    depth: int = 0
    priority: float = 0.0
    parent: str | None = None


@dataclass(slots=True)
class CrawlState:
    job_id: str
    start_url: str
    pending: list[dict[str, Any]] = field(default_factory=list)
    visited: list[str] = field(default_factory=list)
    failed: list[dict[str, str]] = field(default_factory=list)
    pages: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    status: str = "pending"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CrawlState:
        return cls(**data)


@dataclass(slots=True)
class CrawlResult:
    job_id: str
    start_url: str
    pages: list[ExtractedPage]
    visited: list[str]
    failed: list[dict[str, str]]
    stats: dict[str, Any]
    resumed: bool = False
    status: str = "completed"


class CrawlEngine:
    def __init__(
        self,
        config: Config,
        fetcher: Fetcher,
        extractor: Extractor,
        *,
        state_dir: str | None = None,
    ) -> None:
        self.config = config
        self.fetcher = fetcher
        self.extractor = extractor
        self.state_dir = Path(state_dir or config.crawl.state_dir)
        self.robots = RobotsPolicy(fetcher)
        self._jobs: dict[str, CrawlResult] = {}
        self._cancelled: set[str] = set()

    # ---- public API -----------------------------------------------------
    async def crawl(
        self,
        url: str,
        *,
        max_pages: int | None = None,
        max_depth: int | None = None,
        include_patterns: list[str] | None = None,
        exclude_patterns: list[str] | None = None,
        same_domain_only: bool | None = None,
        resume: bool = True,
        discover_sitemap: bool = True,
        block_ads: bool = True,
        job_id: str | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> CrawlResult:
        await self.fetcher.guard.validate_url(url)
        cfg = self.config.crawl
        max_pages = max(1, min(max_pages or cfg.max_pages, 500))
        max_depth = max(0, min(max_depth if max_depth is not None else cfg.max_depth, 8))
        include = include_patterns if include_patterns is not None else list(cfg.include_patterns)
        exclude = exclude_patterns if exclude_patterns is not None else list(cfg.exclude_patterns)
        same_domain = same_domain_only if same_domain_only is not None else cfg.same_domain_only
        root_domain = domain_of(url)
        job_id = job_id or hashlib.sha1(f"{canonical_url(url)}|{max_pages}|{max_depth}".encode()).hexdigest()[:12]

        state = self._load_state(job_id) if resume else None
        resumed = state is not None
        already_completed = resumed and state is not None and state.status == "completed"
        if state is None:
            state = CrawlState(job_id=job_id, start_url=url, status="running")
            heap: list[tuple[float, int, CrawlTask]] = []
            counter = 0
            heapq.heappush(heap, (-1.0, counter, CrawlTask(url=url, depth=0, priority=1.0)))
            visited: set[str] = set()
            seen: set[str] = set()
            failed: list[dict[str, str]] = []
            pages: list[ExtractedPage] = []
            sitemap_count = 0
        else:
            heap = [(-float(item.get("priority", 0.5)), idx, CrawlTask(**item)) for idx, item in enumerate(state.pending)]
            heapq.heapify(heap)
            counter = len(heap)
            visited = set(state.visited)
            seen = set(state.visited) | {item.get("url", "") for item in state.pending}
            failed = list(state.failed)
            pages = [p if isinstance(p, ExtractedPage) else ExtractedPage(**p) for p in state.pages]
            sitemap_count = int(state.stats.get("sitemap_urls", 0))
            state.status = "running"

        if not resumed and discover_sitemap:
            try:
                sitemap_urls = await discover_sitemaps(self.fetcher, url, max_urls=min(max_pages * 5, 2000))
                sitemap_count = len(sitemap_urls)
                for candidate in sitemap_urls:
                    if not self._url_allowed(candidate, root_domain, same_domain, include, exclude):
                        continue
                    key = canonical_url(candidate)
                    if key in seen:
                        continue
                    seen.add(key)
                    counter += 1
                    priority = self._priority(candidate, depth=1)
                    heapq.heappush(heap, (-priority, counter, CrawlTask(url=candidate, depth=1, priority=priority)))
            except Exception:
                pass

        semaphore = asyncio.Semaphore(max(1, cfg.per_domain_concurrency))
        global_sem = asyncio.Semaphore(max(1, cfg.global_concurrency))
        last_request: dict[str, float] = {}
        delay_lock = asyncio.Lock()
        fetched_hashes: set[str] = set(content_fingerprint(p.text) for p in pages if p.text)
        started = time.perf_counter()
        processed = 0

        while heap and len(visited) < max_pages:
            if cancel_event is not None and cancel_event.is_set():
                state.status = "cancelled"
                break
            if job_id in self._cancelled:
                state.status = "cancelled"
                break
            _, _, task = heapq.heappop(heap)
            canonical = canonical_url(task.url)
            if canonical in visited:
                continue
            if task.depth > max_depth:
                continue
            if not self._url_allowed(task.url, root_domain, same_domain, include, exclude):
                continue
            # Politeness: robots.txt + per-host delay.
            if self.config.fetch.respect_robots and not await self.robots.allowed(task.url):
                failed.append({"url": task.url, "error": "disallowed by robots.txt"})
                continue
            host = domain_of(task.url)
            robots_delay = await self.robots.crawl_delay(task.url) if self.config.fetch.respect_robots else 0.0
            delay = max(cfg.request_delay_s, robots_delay)
            async with delay_lock:
                wait = delay - (time.monotonic() - last_request.get(host, 0.0))
                if wait > 0:
                    await asyncio.sleep(min(wait, 10.0))
                last_request[host] = time.monotonic()

            async with semaphore, global_sem:
                if cancel_event is not None and cancel_event.is_set():
                    state.status = "cancelled"
                    break
                try:
                    page = await self.extractor.extract(
                        task.url,
                        options=ExtractorOptions(max_chars=60_000, include_links=True, render_js=False, block_ads=block_ads),
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    failed.append({"url": task.url, "error": str(exc)[:300]})
                    visited.add(canonical)
                    continue
            processed += 1
            visited.add(canonical)
            # Similar-page detection: exact fingerprint and near-duplicate ratio.
            fingerprint = content_fingerprint(page.text)
            near_duplicate = False
            if fingerprint in fetched_hashes:
                near_duplicate = True
            elif page.text and pages:
                sample = page.text[:3000]
                for existing in pages[-25:]:
                    if existing.text and _similarity(sample, existing.text[:3000]) >= 0.92:
                        near_duplicate = True
                        break
            if not near_duplicate:
                fetched_hashes.add(fingerprint)
                pages.append(page)
            else:
                page.metadata["near_duplicate_of"] = "an earlier crawled page"

            # Enqueue discovered links.
            if task.depth < max_depth and not near_duplicate:
                for link in page.links:
                    key = canonical_url(link)
                    if key in visited or key in seen:
                        continue
                    if not self._url_allowed(link, root_domain, same_domain, include, exclude):
                        continue
                    seen.add(key)
                    counter += 1
                    priority = self._priority(link, depth=task.depth + 1, parent_url=task.url)
                    heapq.heappush(heap, (-priority, counter, CrawlTask(url=link, depth=task.depth + 1, priority=priority, parent=task.url)))

            # Persist periodically for resume.
            if processed % 5 == 0:
                self._save_state(state, heap, visited, failed, pages, sitemap_count)

        if state.status not in {"cancelled"}:
            state.status = "completed"
        self._save_state(state, heap, visited, failed, pages, sitemap_count)
        result = CrawlResult(
            job_id=job_id,
            start_url=url,
            pages=pages,
            visited=sorted(visited),
            failed=failed,
            stats={
                "pages_extracted": len(pages),
                "urls_visited": len(visited),
                "failed": len(failed),
                "pending": len(heap),
                "sitemap_urls": sitemap_count,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                "limits": {"max_pages": max_pages, "max_depth": max_depth},
                "already_completed": already_completed,
            },
            resumed=resumed,
            status=state.status,
        )
        self._jobs[job_id] = result
        return result

    def cancel(self, job_id: str) -> bool:
        if job_id in self._jobs:
            self._cancelled.add(job_id)
            return True
        return False

    def status(self, job_id: str) -> dict[str, Any] | None:
        state = self._load_state(job_id)
        if state is None and job_id not in self._jobs:
            return None
        if state is not None:
            return {
                "job_id": state.job_id,
                "status": state.status,
                "start_url": state.start_url,
                "pages": len(state.pages),
                "visited": len(state.visited),
                "pending": len(state.pending),
                "failed": len(state.failed),
                "updated_at": state.updated_at,
                "stats": state.stats,
            }
        result = self._jobs[job_id]
        return {"job_id": job_id, "status": result.status, "stats": result.stats}

    # ---- helpers --------------------------------------------------------
    def _priority(self, url: str, *, depth: int, parent_url: str | None = None) -> float:
        score = 1.0 / (1.0 + depth)
        path = urlsplit(url).path.lower()
        if path.endswith((".pdf", ".md", ".txt")):
            score += 0.2
        if any(segment in path for segment in ("/docs", "/documentation", "/reference", "/api", "/guide")):
            score += 0.25
        if url_depth(url) > 5:
            score -= 0.2
        if any(part in path for part in ("/login", "/signup", "/cart", "/checkout", "/logout")):
            score -= 0.5
        if parent_url and domain_of(parent_url) == domain_of(url):
            score += 0.05
        return round(max(0.01, score), 4)

    def _url_allowed(
        self,
        url: str,
        root_domain: str,
        same_domain: bool,
        include: list[str],
        exclude: list[str],
    ) -> bool:
        try:
            parts = urlsplit(url)
        except ValueError:
            return False
        if parts.scheme not in {"http", "https"}:
            return False
        if same_domain and domain_of(url) != root_domain:
            return False
        path = parts.path or "/"
        if include and not any(fnmatch.fnmatch(path, pattern) for pattern in include):
            return False
        if exclude and any(fnmatch.fnmatch(path, pattern) for pattern in exclude):
            return False
        if any(path.lower().endswith(ext) for ext in (".jpg", ".png", ".gif", ".css", ".js", ".zip", ".exe", ".mp4", ".svg", ".ico", ".woff", ".woff2")):
            return False
        return True

    def _state_path(self, job_id: str) -> Path:
        return self.state_dir / f"crawl_{job_id}.json"

    def _save_state(
        self,
        state: CrawlState,
        heap: list[tuple[float, int, CrawlTask]],
        visited: set[str],
        failed: list[dict[str, str]],
        pages: list[ExtractedPage],
        sitemap_count: int,
    ) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            state.pending = [asdict(task) for _, _, task in heap]
            state.visited = sorted(visited)
            state.failed = failed[-200:]
            state.pages = [page.to_dict(include_html=False) for page in pages]
            state.stats = {
                "pages_extracted": len(pages),
                "urls_visited": len(visited),
                "failed": len(failed),
                "sitemap_urls": sitemap_count,
            }
            state.updated_at = time.time()
            path = self._state_path(state.job_id)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state.to_dict(), ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except Exception:
            pass

    def _load_state(self, job_id: str) -> CrawlState | None:
        path = self._state_path(job_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            raw_pages = data.get("pages") or []
            pages: list[ExtractedPage] = []
            for item in raw_pages:
                if isinstance(item, ExtractedPage):
                    pages.append(item)
                elif isinstance(item, dict):
                    # ``to_dict`` includes the computed ``domain`` property; the
                    # dataclass constructor does not accept it.
                    allowed = {f for f in ExtractedPage.__dataclass_fields__}
                    pages.append(ExtractedPage(**{k: v for k, v in item.items() if k in allowed}))
            data["pages"] = pages
            return CrawlState.from_dict(data)
        except Exception:
            return None
