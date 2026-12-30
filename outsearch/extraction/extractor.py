"""Multi-method content extraction with automatic fallbacks.

Pipeline for HTML:
1. Trafilatura (best precision/recall trade-off on articles, docs, forums).
2. Readability-style main-block extraction + markdownify (when Trafilatura is thin).
3. Clean HTML-to-text fallback (when the page is JS-rendered or unusual).
4. Optional Playwright render for JavaScript-heavy pages (explicit flag, or when
   static extraction yields almost no text).

PDFs are parsed with pypdf; JSON is rendered as pretty Markdown; plain text and
Markdown are normalised directly. Every method returns Markdown, plain text,
metadata, internal links and a provenance record of which method produced it.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from ..cache.disk import DiskCache, PageCacheEntry
from ..errors import ExtractionError
from ..fetch import Fetcher, RawResponse
from ..models import ExtractedPage, canonical_url
from ..security.injection import scan_prompt_injection
from .readability import extract_main_html

try:
    import trafilatura
except Exception:  # pragma: no cover
    trafilatura = None

try:
    from markdownify import markdownify as md
except Exception:  # pragma: no cover
    md = None

try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover
    PdfReader = None


_SKIP_LINK_SCHEMES = ("javascript:", "mailto:", "tel:", "data:", "blob:")
_SKIP_EXTENSIONS = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp", ".tiff",
    ".css", ".js", ".mjs", ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".mp3", ".mp4", ".avi", ".mov", ".mkv", ".wav", ".ogg", ".webm",
    ".zip", ".rar", ".7z", ".gz", ".tar", ".exe", ".dmg", ".msi",
)
_TRACKING_QUERY = re.compile(r"^(utm_|fbclid|gclid|mc_cid|mc_eid)", re.I)


def normalize_markdown(text: str) -> str:
    """Collapse excessive blank lines while preserving code blocks and lists."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _clean_title(title: str | None) -> str:
    if not title:
        return ""
    title = " ".join(title.split())
    return title[:400]


def _extract_links(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "lxml")
    seen: set[str] = set()
    links: list[str] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href", "")).strip()
        if not href or href.startswith("#") or href.lower().startswith(_SKIP_LINK_SCHEMES):
            continue
        absolute = urljoin(base_url, href)
        parts = urlsplit(absolute)
        if parts.scheme not in {"http", "https"}:
            continue
        path = parts.path.lower()
        if any(path.endswith(ext) for ext in _SKIP_EXTENSIONS):
            continue
        # Strip fragments and tracking params for dedup.
        clean = f"{parts.scheme}://{parts.netloc}{parts.path}"
        if parts.query:
            kept = [p for p in parts.query.split("&") if not _TRACKING_QUERY.match(p.split("=", 1)[0])]
            if kept:
                clean += "?" + "&".join(kept)
        if clean not in seen:
            seen.add(clean)
            links.append(clean)
    return links


def _meta_from_html(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "lxml")
    meta: dict[str, Any] = {}
    for tag in soup.find_all("meta"):
        key = tag.get("property") or tag.get("name") or tag.get("itemprop")
        content = tag.get("content")
        if not key or not content:
            continue
        key = str(key).lower().strip()
        if key in {"og:title", "og:description", "og:type", "og:site_name", "og:image", "og:url",
                   "article:published_time", "article:modified_time", "article:author",
                   "twitter:title", "twitter:description", "description", "author",
                   "keywords", "date", "datepublished", "datemodified", "robots", "viewport"}:
            meta.setdefault(key, " ".join(str(content).split())[:2000])
    for link in soup.find_all("link", rel=True):
        rel = " ".join(link.get("rel", [])).lower()
        if rel == "canonical" and link.get("href"):
            meta.setdefault("canonical", link.get("href"))
    lang = soup.find("html", lang=True)
    if lang:
        meta.setdefault("lang", lang.get("lang"))
    return meta


def _first_meta(meta: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = meta.get(key)
        if value:
            return str(value)
    return None


def _looks_like_json(text: str, content_type: str) -> bool:
    if "json" in content_type:
        return True
    stripped = text.lstrip()[:1]
    return stripped in {"{", "["} and len(text) < 5_000_000


def _json_to_markdown(text: str) -> str:
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return ""
    pretty = json.dumps(obj, indent=2, ensure_ascii=False)
    return f"```json\n{pretty[:180_000]}\n```"


def extract_html_static(html: str, url: str = "") -> tuple[str, str, str, str]:
    """Return (title, markdown, text, method) using static methods only."""
    if not html or not html.strip():
        return "", "", "", ""
    meta = _meta_from_html(html)
    fallback_title = _clean_title(_first_meta(meta, ("og:title", "twitter:title", "description")))

    # 1) Trafilatura
    if trafilatura is not None:
        try:
            extracted = trafilatura.extract(
                html,
                url=url or None,
                output_format="markdown",
                include_links=True,
                include_images=False,
                include_tables=True,
                include_comments=False,
                include_formatting=True,
                favor_recall=True,
                with_metadata=True,
            )
            if extracted:
                title = ""
                text = ""
                try:
                    from trafilatura.metadata import extract_metadata

                    md_obj = extract_metadata(html)
                    if md_obj:
                        title = _clean_title(getattr(md_obj, "title", None))
                        text = (getattr(md_obj, "text", None) or "").strip()
                except Exception:
                    pass
                # Trafilatura's markdown output already includes the title as a heading.
                markdown = normalize_markdown(extracted)
                if not title:
                    title = fallback_title or _heading_title(html)
                plain = text or markdown_to_text(markdown)
                if len(plain) >= 80:
                    return title, markdown, plain, "trafilatura"
        except Exception:
            pass

    # 2) Readability-style block + markdownify
    try:
        title, main_html = extract_main_html(html)
        title = _clean_title(title) or fallback_title or _heading_title(html)
        if md is not None and main_html:
            markdown = normalize_markdown(
                md(main_html, heading_style="ATX", bullets="-", strip=["script", "style", "noscript"])
            )
            plain = markdown_to_text(markdown)
            if len(plain) >= 80:
                return title, markdown, plain, "readability"
    except Exception:
        pass

    # 3) Clean HTML fallback
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "template", "svg", "canvas", "iframe"]):
        tag.decompose()
    body = soup.body or soup
    if md is not None:
        markdown = normalize_markdown(md(str(body), heading_style="ATX", bullets="-"))
    else:  # pragma: no cover
        markdown = normalize_markdown(body.get_text("\n", strip=True))
    plain = markdown_to_text(markdown)
    title = _clean_title((soup.title.get_text() if soup.title else "") or fallback_title or _heading_title(html))
    return title, markdown, plain, "html_fallback"


def _heading_title(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    h1 = soup.find("h1")
    if h1:
        return _clean_title(h1.get_text(" ", strip=True))
    return ""


def markdown_to_text(markdown: str) -> str:
    text = re.sub(r"```.*?```", " ", markdown, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^[#>\-*+\d.\s]+", "", text, flags=re.M)
    text = re.sub(r"[`*_~|]", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _extract_pdf(body: bytes, max_chars: int) -> tuple[str, str, int]:
    if PdfReader is None:
        raise ExtractionError(
            "PDF extraction requires the optional 'pdf' extra",
            detail="Install it with: pip install 'outsearch[pdf]'",
        )
    reader = PdfReader(io.BytesIO(body))
    if len(reader.pages) > 200:
        raise ExtractionError("PDF has too many pages (limit 200)")
    pages: list[str] = []
    total = 0
    for index, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        text = text.strip()
        if text:
            pages.append(f"<!-- page {index + 1} -->\n\n{text}")
            total += len(text)
        if total > max_chars:
            break
    markdown = normalize_markdown("\n\n".join(pages))
    return markdown, markdown_to_text(markdown), len(reader.pages)


def _extract_pdf_metadata(body: bytes) -> dict[str, Any]:
    if PdfReader is None:
        return {}
    try:
        reader = PdfReader(io.BytesIO(body))
        info = reader.metadata or {}
        return {
            "pdf_pages": len(reader.pages),
            "pdf_title": str(info.get("/Title", ""))[:300] or None,
            "pdf_author": str(info.get("/Author", ""))[:300] or None,
            "pdf_created": str(info.get("/CreationDate", ""))[:80] or None,
        }
    except Exception:
        return {}


@dataclass(slots=True)
class ExtractorOptions:
    render_js: bool = False
    include_links: bool = True
    max_chars: int = 200_000
    min_text_chars_for_js_fallback: int = 160
    scan_injection: bool = True
    block_ads: bool = True
    extra_metadata: dict[str, Any] = field(default_factory=dict)


def _page_from_cache_dict(data: dict[str, Any]) -> ExtractedPage:
    """Rebuild an ExtractedPage from a cached dict, ignoring computed fields."""
    allowed = set(ExtractedPage.__dataclass_fields__)
    return ExtractedPage(**{k: v for k, v in data.items() if k in allowed})


class Extractor:
    """Fetch-and-extract façade used by every higher layer."""

    def __init__(
        self,
        fetcher: Fetcher,
        *,
        playwright_timeout_ms: int = 20000,
        disk_cache: DiskCache | None = None,
        cache_mode: str = "auto",
    ) -> None:
        self.fetcher = fetcher
        self.playwright_timeout_ms = playwright_timeout_ms
        self._playwright_lock = None
        self._adfilter: Any | None = None
        self._disk_cache = disk_cache
        self._cache_lock = asyncio.Lock()
        # ``auto`` uses the disk cache when the fetcher config enables it, ``off``
        # disables it (benchmarks), ``bypass`` ignores reads but refreshes writes.
        self.cache_mode = cache_mode
        self._background: set[asyncio.Task[Any]] = set()

    def _cache_enabled(self) -> bool:
        if self.cache_mode == "off" or self._disk_cache is None:
            return False
        return True

    def _cache_ttl(self) -> tuple[float, float]:
        cfg = self.fetcher.config
        return float(cfg.cache_disk_ttl_s), float(cfg.cache_stale_ttl_s)

    async def _store_page(self, url: str, page: ExtractedPage, response: RawResponse | None = None) -> None:
        if not self._cache_enabled():
            return
        payload = page.to_dict(include_html=False)
        etag = response.headers.get("etag") if response is not None else None
        modified = response.headers.get("last-modified") if response is not None else None
        try:
            await self._disk_cache.set_page(canonical_url(url), payload, etag=etag, last_modified=modified)  # type: ignore[union-attr]
        except Exception:
            pass

    async def _revalidate(self, url: str, entry: PageCacheEntry) -> None:
        """Silent background refresh for stale entries (stale-while-revalidate)."""
        try:
            page = await self.extract(url, options=ExtractorOptions(block_ads=True))
            if page.text:
                await self._store_page(url, page)
        except Exception:
            # Keep serving the stale copy if the refresh fails.
            pass

    async def _get_adfilter(self) -> Any:
        if self._adfilter is None:
            from ..security.adblock import get_default_filter_manager

            self._adfilter = await get_default_filter_manager().get_filter()
        return self._adfilter

    async def extract(self, url: str, *, options: ExtractorOptions | None = None) -> ExtractedPage:
        opts = options or ExtractorOptions()
        started = time.perf_counter()
        if self._cache_enabled() and self.cache_mode != "bypass":
            entry = await self._disk_cache.get_page(canonical_url(url))  # type: ignore[union-attr]
            if entry is not None:
                fresh_ttl, stale_ttl = self._cache_ttl()
                if entry.is_fresh(fresh_ttl):
                    page = _page_from_cache_dict(entry.page)
                    page.metadata["cache"] = "disk-fresh"
                    page.elapsed_ms = (time.perf_counter() - started) * 1000
                    return page
                if entry.is_usable(stale_ttl):
                    page = _page_from_cache_dict(entry.page)
                    page.metadata["cache"] = "disk-stale"
                    page.elapsed_ms = (time.perf_counter() - started) * 1000
                    if self.fetcher.config.stale_while_revalidate:
                        async with self._cache_lock:
                            task = asyncio.create_task(self._revalidate(url, entry))
                            self._background.add(task)
                            task.add_done_callback(self._background.discard)
                    return page
        response = await self.fetcher.fetch(url, timeout_s=self.fetcher.config.timeout_s)
        page = await self.extract_response(response, options=opts)
        # Automatic ad-filter fallback: if the page is blocked/empty/anti-adblock,
        # retry once without the ad filter. If it is still refused, abandon cleanly.
        if opts.block_ads and page.content_type in {"text/html", "application/xhtml+xml"}:
            from ..security.adblock import looks_blocked

            if looks_blocked(page.text, status=response.status):
                page.metadata["adblock_fallback"] = "attempted"
                retry_opts = ExtractorOptions(
                    render_js=opts.render_js,
                    include_links=opts.include_links,
                    max_chars=opts.max_chars,
                    min_text_chars_for_js_fallback=opts.min_text_chars_for_js_fallback,
                    scan_injection=opts.scan_injection,
                    block_ads=False,
                )
                try:
                    retry_response = await self.fetcher.fetch(url, timeout_s=self.fetcher.config.timeout_s)
                    retried = await self.extract_response(retry_response, options=retry_opts)
                    if not looks_blocked(retried.text, status=retry_response.status, markers=False):
                        retried.metadata["adblock_fallback"] = "succeeded_without_filter"
                        retried.elapsed_ms = (time.perf_counter() - started) * 1000
                        await self._store_page(url, retried, retry_response)
                        return retried
                    page.metadata["adblock_fallback"] = "still_blocked_without_filter"
                    page.warnings.append(
                        "Access remains refused even without ad filtering (paywall, IP block or anti-bot); URL abandoned."
                    )
                except Exception as exc:
                    page.metadata["adblock_fallback"] = f"retry_failed: {type(exc).__name__}"
        page.elapsed_ms = (time.perf_counter() - started) * 1000
        if page.text and page.status_code == 200:
            await self._store_page(url, page, response)
        return page

    async def extract_response(self, response: RawResponse, *, options: ExtractorOptions | None = None) -> ExtractedPage:
        opts = options or ExtractorOptions()
        started = time.perf_counter()
        content_type = response.content_type
        final_url = response.final_url or response.url
        page = ExtractedPage(
            url=response.url,
            final_url=final_url,
            status_code=response.status,
            content_type=content_type,
            truncated=response.truncated,
        )

        if content_type == "application/pdf" or final_url.lower().split("?")[0].endswith(".pdf"):
            page.method = "pdf"
            page.markdown, page.text, _ = _extract_pdf(response.body, opts.max_chars)
            page.metadata.update(_extract_pdf_metadata(response.body))
            page.title = str(page.metadata.get("pdf_title") or final_url.rsplit("/", 1)[-1])
            page.author = page.metadata.get("pdf_author")
            page.published = page.metadata.get("pdf_created")
            page.markdown = page.markdown[: opts.max_chars]
            page.text = page.text[: opts.max_chars]
            page.elapsed_ms = (time.perf_counter() - started) * 1000
            return page

        text_body = response.text
        if content_type in {"application/json", "application/ld+json", "application/x-ndjson"} or _looks_like_json(text_body[:2000], content_type):
            page.method = "json"
            page.markdown = normalize_markdown(_json_to_markdown(text_body))
            page.text = markdown_to_text(page.markdown)
            page.title = final_url.rstrip("/").rsplit("/", 1)[-1] or final_url
            page.metadata["json"] = True
            page.elapsed_ms = (time.perf_counter() - started) * 1000
            return page

        if content_type in {"text/plain", "text/markdown", "text/x-markdown"}:
            page.method = "plain"
            page.markdown = normalize_markdown(text_body)
            page.text = page.markdown if "markdown" not in content_type else markdown_to_text(page.markdown)
            page.title = final_url.rstrip("/").rsplit("/", 1)[-1] or final_url
            page.elapsed_ms = (time.perf_counter() - started) * 1000
            return page

        if content_type and not (content_type.startswith("text/") or content_type in {"application/xhtml+xml", "application/xml"}):
            page.warnings.append(f"Unsupported content type: {content_type}")
            page.method = "binary"
            page.markdown = ""
            page.text = ""
            page.metadata["bytes"] = len(response.body)
            page.elapsed_ms = (time.perf_counter() - started) * 1000
            return page

        html = text_body
        page.html = html
        meta = _meta_from_html(html)
        page.metadata.update(meta)
        page.language = _first_meta(meta, ("lang",))
        page.published = _first_meta(meta, ("article:published_time", "datepublished", "date", "datePublished"))
        page.author = _first_meta(meta, ("author", "article:author"))

        title, markdown, plain, method = extract_html_static(html, final_url)
        page.title, page.markdown, page.text, page.method = title, markdown, plain, method

        # Optional JS rendering: explicit request, or static extraction is too thin.
        need_js = opts.render_js or (len(plain) < opts.min_text_chars_for_js_fallback and _looks_js_heavy(html))
        if need_js:
            rendered = await self._render_with_playwright(final_url, block_ads=opts.block_ads)
            if rendered and len(rendered[2]) > len(plain) * 1.15 + 40:
                r_title, r_markdown, r_plain, r_method = extract_html_static(rendered[0], final_url)
                page.title = r_title or page.title
                page.markdown, page.text, page.method = r_markdown, r_plain, r_method
                page.html = rendered[0]
                page.metadata["rendered_with"] = "playwright"
                if opts.block_ads:
                    page.metadata["adblock"] = "enabled"
                page.warnings.append("Static extraction was thin; JavaScript rendering supplied the content.")
            elif opts.render_js:
                page.warnings.append("JavaScript rendering requested but did not improve extraction.")

        # HTML-level ad node cleanup (complements network filtering for static fetches).
        if opts.block_ads:
            from ..security.adblock import clean_html_ads

            len(page.markdown or "")
            cleaned_html = clean_html_ads(page.html or html)
            if cleaned_html != (page.html or html):
                c_title, c_markdown, c_plain, c_method = extract_html_static(cleaned_html, final_url)
                if c_plain and len(c_plain) >= max(60, int(len(page.text) * 0.5)):
                    page.title = c_title or page.title
                    page.markdown, page.text, page.method = c_markdown, c_plain, f"{c_method}+adclean"
                    page.metadata["html_ad_nodes_removed"] = True
                    page.html = cleaned_html

        page.markdown = page.markdown[: opts.max_chars]
        page.text = page.text[: opts.max_chars]
        if opts.include_links:
            page.links = _extract_links(page.html or html, final_url)
        if opts.scan_injection:
            findings = scan_prompt_injection(page.text[:20000])
            if findings:
                page.metadata["untrusted_content_warnings"] = findings
        page.elapsed_ms = (time.perf_counter() - started) * 1000
        return page

    async def _render_with_playwright(self, url: str, *, block_ads: bool = True) -> tuple[str, str, str] | None:
        """Render with Chromium in an isolated context. Returns (html, markdown, text).

        Network interception (``page.route``) applies ad/tracker rules before any
        asset is downloaded, then blocks heavy resource types for speed.
        """
        # Re-validate URL immediately before navigation.
        await self.fetcher.guard.validate_url(url)
        try:
            from playwright.async_api import async_playwright
        except Exception:
            # Optional 'browser' extra: rendering is skipped, static extraction is kept.
            return None
        adfilter = await self._get_adfilter() if block_ads else None
        page_host = urlsplit(url).hostname or ""
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
                try:
                    context = await browser.new_context(
                        user_agent=self.fetcher.config.user_agent,
                        viewport={"width": 1280, "height": 900},
                        java_script_enabled=True,
                        ignore_https_errors=False,
                    )
                    page = await context.new_page()

                    async def _route(route: Any) -> None:
                        request_url = route.request.url
                        try:
                            await self.fetcher.guard.validate_url(request_url)
                        except Exception:
                            await route.abort()
                            return
                        resource_type = route.request.resource_type
                        if adfilter is not None and adfilter.should_block(request_url, resource_type, page_host):
                            await route.abort()
                            return
                        if resource_type in {"image", "media", "font"}:
                            await route.abort()
                            return
                        await route.continue_()

                    await page.route("**/*", _route)
                    await page.goto(url, wait_until="domcontentloaded", timeout=self.playwright_timeout_ms)
                    try:
                        await page.wait_for_load_state("networkidle", timeout=4000)
                    except Exception:
                        pass
                    html = await page.content()
                    await context.close()
                    return html, "", ""
                finally:
                    await browser.close()
        except Exception:
            return None


def _looks_js_heavy(html: str) -> bool:
    if not html:
        return False
    lower = html.lower()
    signals = 0
    if "__next_data__" in lower or "data-reactroot" in lower or "ng-version" in lower:
        signals += 1
    if "<noscript" in lower and "enable javascript" in lower:
        signals += 2
    if len(re.findall(r"<script", lower)) >= 4:
        signals += 1
    if re.search(r"id=[\"'](?:root|app|__next)[\"']", lower):
        signals += 1
    return signals >= 2
