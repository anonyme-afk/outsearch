"""Sitemap discovery: robots.txt directives, /sitemap.xml and sitemap indexes."""

from __future__ import annotations

from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from ..fetch import Fetcher

_MAX_SITEMAP_URLS = 5000
_MAX_SITEMAPS = 8


def parse_sitemap_xml(xml_text: str) -> tuple[list[str], list[str]]:
    """Return (page_urls, nested_sitemap_urls). Namespace-agnostic."""
    try:
        root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except ET.ParseError:
        return [], []
    pages: list[str] = []
    nested: list[str] = []
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1].lower()
        loc = None
        for child in element:
            if child.tag.rsplit("}", 1)[-1].lower() == "loc":
                loc = (child.text or "").strip()
                break
        if not loc:
            continue
        if tag == "url":
            if loc.startswith(("http://", "https://")):
                pages.append(loc)
        elif tag == "sitemap":
            nested.append(loc)
    return pages, nested


async def _robots_sitemaps(fetcher: Fetcher, origin: str) -> list[str]:
    try:
        resp = await fetcher.fetch(f"{origin}/robots.txt", timeout_s=6.0, max_bytes=256_000, retries=0)
        if resp.status != 200:
            return []
    except Exception:
        return []
    sitemaps: list[str] = []
    for line in resp.text.splitlines():
        if line.lower().startswith("sitemap:"):
            candidate = line.split(":", 1)[1].strip()
            if candidate.startswith(("http://", "https://")):
                sitemaps.append(candidate)
    return sitemaps


async def discover_sitemaps(fetcher: Fetcher, base_url: str, *, max_urls: int = _MAX_SITEMAP_URLS) -> list[str]:
    """Discover page URLs from sitemap.xml/index, bounded and cycle-safe."""
    parts = urlsplit(base_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    queue = await _robots_sitemaps(fetcher, origin)
    if not queue:
        queue = [f"{origin}/sitemap.xml"]
    visited: set[str] = set()
    pages: list[str] = []
    seen_pages: set[str] = set()
    while queue and len(visited) < _MAX_SITEMAPS and len(pages) < max_urls:
        sitemap_url = queue.pop(0)
        if sitemap_url in visited:
            continue
        visited.add(sitemap_url)
        try:
            resp = await fetcher.fetch(sitemap_url, timeout_s=8.0, max_bytes=3_000_000, retries=0)
            if resp.status != 200:
                continue
            page_urls, nested = parse_sitemap_xml(resp.text)
        except Exception:
            continue
        for page_url in page_urls:
            if page_url not in seen_pages:
                seen_pages.add(page_url)
                pages.append(page_url)
                if len(pages) >= max_urls:
                    break
        queue.extend(nested)
    return pages
