"""Ad/tracker filtering with EasyList/EasyPrivacy and automatic fallback.

Design
------
1. A pure-Python filter engine parses the common subset of Adblock Plus syntax:
   domain anchors (``||example.com^``), path substrings, regex rules, exceptions
   (``@@``), options (``$script,image``), and cosmetic rules are ignored.
2. Rules are applied to *network requests* (URL + resource type), so blocked
   assets are never downloaded.
3. List files are stored locally and refreshed on demand. If no list is
   available and the network is unreachable, filtering degrades to a built-in
   baseline list (no external dependency required).
4. The headless browser (Playwright) applies the same engine in ``page.route``.
5. Fallback: if a page appears blocked/empty/anti-adblock, the extractor retries
   once with filtering disabled. If it is still inaccessible, the URL is
   abandoned cleanly and other sources are used.

The optional ``adblock`` package (Rust engine) is used automatically when
installed; the pure-Python engine remains the zero-dependency path.
"""

from __future__ import annotations

import asyncio
import gzip
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

try:  # Optional Rust-backed engine.
    import adblock as _adblock  # type: ignore
except Exception:  # pragma: no cover
    _adblock = None

EASYLIST_URLS = (
    "https://easylist.to/easylist/easylist.txt",
    "https://easylist.to/easylist/easyprivacy.txt",
    "https://raw.githubusercontent.com/easylist/easylist/master/easylist/easylist_adservers.txt",
)

# A small, transparent baseline used when no list has been downloaded yet.
_BASELINE = (
    "||doubleclick.net^",
    "||googlesyndication.com^",
    "||googleadservices.com^",
    "||google-analytics.com^",
    "||googletagmanager.com^",
    "||adservice.google.com^",
    "||amazon-adsystem.com^",
    "||facebook.net^$third-party",
    "||scorecardresearch.com^",
    "||hotjar.com^",
    "||segment.io^",
    "||mixpanel.com^",
    "||taboola.com^",
    "||outbrain.com^",
    "||criteo.com^",
    "||pubmatic.com^",
    "||rubiconproject.com^",
    "||adnxs.com^",
    "||quantserve.com^",
    "||zedo.com^",
    "||popads.net^",
    "||propellerads.com^",
)


@dataclass(slots=True)
class FilterRule:
    pattern: str
    is_regex: bool = False
    exception: bool = False
    domains: tuple[str, ...] = ()
    resource_types: frozenset[str] = frozenset()
    third_party_only: bool = False


@dataclass(slots=True)
class FilterStats:
    checked: int = 0
    blocked: int = 0
    by_type: dict[str, int] = field(default_factory=dict)


class AdFilter:
    """Adblock-Plus-compatible subset matcher."""

    def __init__(self, rules: Iterable[str] = (), *, use_rust: bool = True) -> None:
        self.rules: list[FilterRule] = []
        self.exceptions: list[FilterRule] = []
        self.stats = FilterStats()
        self._rust = None
        if use_rust and _adblock is not None:
            try:
                self._rust = _adblock.AdblockEngine()
            except Exception:
                self._rust = None
        for line in rules:
            self.add_rule(line)

    def add_rule(self, line: str) -> None:
        line = line.strip()
        if not line or line.startswith(("!", "[Adblock", "#")):
            return
        # Cosmetic rules are irrelevant for network filtering.
        if "##" in line or "#@#" in line or "#?#" in line:
            return
        exception = line.startswith("@@")
        if exception:
            line = line[2:]
        options: set[str] = set()
        if "$" in line:
            body, _, opt = line.rpartition("$")
            if body:
                line = body
                options = {o.strip().lower() for o in opt.split(",") if o.strip()}
        domains: list[str] = []
        if "domain=" in " ".join(options):
            for option in list(options):
                if option.startswith("domain="):
                    domains = [d.strip().lstrip("~") for d in option[7:].split("|") if d.strip()]
                    options.discard(option)
        resource_types = frozenset(
            o for o in options if o in {"script", "image", "stylesheet", "object", "xmlhttprequest", "subdocument", "media", "font", "websocket", "ping", "document"}
        )
        third_party_only = "third-party" in options
        is_regex = line.startswith("/") and line.endswith("/") and len(line) > 2
        rule = FilterRule(
            pattern=line,
            is_regex=is_regex,
            exception=exception,
            domains=tuple(domains),
            resource_types=resource_types,
            third_party_only=third_party_only,
        )
        (self.exceptions if exception else self.rules).append(rule)

    def _matches(self, rule: FilterRule, url: str, resource_type: str, page_host: str | None) -> bool:
        if rule.resource_types and resource_type not in rule.resource_types:
            return False
        host = (urlsplit(url).hostname or "").lower()
        if rule.domains:
            if not any(host == d or host.endswith("." + d) for d in rule.domains):
                return False
        if rule.third_party_only and page_host:
            page = page_host.lower()
            if host == page or host.endswith("." + page):
                return False
        pattern = rule.pattern
        if rule.is_regex:
            try:
                return re.search(pattern[1:-1], url, re.I) is not None
            except re.error:
                return False
        if pattern.startswith("||"):
            body = pattern[2:].split("^", 1)[0]
            domain, _, path_part = body.partition("/")
            domain = domain.lower()
            if not domain:
                return False
            if not (host == domain or host.endswith("." + domain)):
                return False
            if path_part:
                path = urlsplit(url).path.lower()
                return path_part.lower() in path
            return True
        if pattern.startswith("|"):
            return url.startswith(pattern[1:].rstrip("|"))
        if pattern.endswith("|"):
            return url.endswith(pattern[:-1].lstrip("|"))
        if "^" in pattern:
            pattern = pattern.replace("^", "")
        if "*" in pattern:
            regex = re.escape(pattern).replace(r"\*", ".*")
            try:
                return re.search(regex, url, re.I) is not None
            except re.error:
                return False
        return pattern.lower() in url.lower()

    def should_block(self, url: str, resource_type: str = "document", page_host: str | None = None) -> bool:
        self.stats.checked += 1
        if url.startswith(("data:", "blob:", "about:")):
            return False
        if self._rust is not None:
            try:
                if self._rust.check_network_request(url, resource_type):
                    self.stats.blocked += 1
                    self.stats.by_type[resource_type] = self.stats.by_type.get(resource_type, 0) + 1
                    return True
            except Exception:
                pass
        for rule in self.exceptions:
            if self._matches(rule, url, resource_type, page_host):
                return False
        for rule in self.rules:
            if self._matches(rule, url, resource_type, page_host):
                self.stats.blocked += 1
                self.stats.by_type[resource_type] = self.stats.by_type.get(resource_type, 0) + 1
                return True
        return False


class FilterListManager:
    """Downloads and caches EasyList/EasyPrivacy; falls back to the baseline."""

    def __init__(self, cache_dir: str | Path = ".outsearch_cache/filters", *, max_age_s: int = 7 * 86400) -> None:
        self.cache_dir = Path(cache_dir)
        self.max_age_s = max_age_s
        self._filter: AdFilter | None = None
        self._lock = asyncio.Lock()

    def _cached_text(self, url: str) -> str | None:
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", url.rsplit("/", 1)[-1] or "list")[:120]
        path = self.cache_dir / f"{name}.txt"
        if not path.is_file():
            return None
        try:
            return path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return None

    async def _download(self, url: str) -> str | None:
        import aiohttp

        try:
            timeout = aiohttp.ClientTimeout(total=20)
            async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
                async with session.get(url, headers={"User-Agent": "outsearch/0.1 adblock-list-fetch"}) as resp:
                    if resp.status != 200:
                        return None
                    raw = await resp.read()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8", errors="ignore")
        except Exception:
            return None

    async def get_filter(self, *, refresh: bool = False) -> AdFilter:
        async with self._lock:
            if self._filter is not None and not refresh:
                return self._filter
            texts: list[str] = []
            for url in EASYLIST_URLS:
                cached = self._cached_text(url)
                if cached is None or refresh:
                    downloaded = await self._download(url)
                    if downloaded:
                        self.cache_dir.mkdir(parents=True, exist_ok=True)
                        name = re.sub(r"[^A-Za-z0-9_.-]", "_", url.rsplit("/", 1)[-1] or "list")[:120]
                        (self.cache_dir / f"{name}.txt").write_text(downloaded, encoding="utf-8")
                        cached = downloaded
                if cached:
                    texts.append(cached)
            rules: list[str] = list(_BASELINE)
            for text in texts:
                rules.extend(text.splitlines())
            self._filter = AdFilter(rules)
            return self._filter


_DEFAULT_MANAGER = FilterListManager()


def get_default_filter_manager() -> FilterListManager:
    return _DEFAULT_MANAGER


def is_anti_adblock_page(text: str) -> bool:
    lower = (text or "")[:200_000].lower()
    markers = (
        "adblock detected", "ad blocker detected", "disable your adblocker", "disable adblock",
        "turn off your ad blocker", "please disable your ad", "anti-adblock", "adblock wall",
        "bloqueur de publicité", "désactivez votre bloqueur", "adblocker detected",
    )
    return any(marker in lower for marker in markers)


def looks_blocked(page_text: str, *, min_chars: int = 160, status: int = 200, markers: bool = True) -> bool:
    """Detect empty/anti-adblock/refused pages after filtered extraction."""
    if status in {401, 402, 403, 451}:
        return True
    cleaned = " ".join((page_text or "").split())
    if len(cleaned) < min_chars:
        return True
    if markers and is_anti_adblock_page(cleaned):
        return True
    return False


_AD_ATTR_RE = re.compile(
    r"(?:^|[\s_\-])(ad|ads|advert|advertisement|sponsor|sponsored|promo|promoted|banner|dfp|taboola|outbrain|"
    r"doubleclick|adsbygoogle|criteo|prebid|gpt-ad)(?:$|[\s_\-])",
    re.I,
)
_AD_CLASS_TOKENS = {
    "ad", "ads", "advert", "adverts", "advertisement", "advertisements", "advertising",
    "sponsor", "sponsored", "promo", "promoted", "dfp", "taboola", "outbrain",
    "adsbygoogle", "adslot", "ad-slot", "ad-container", "ad-wrapper", "banner-ad",
    "google-ad", "gpt-ad", "sidebar-ad", "sticky-ad",
}
_CONSENT_TOKENS = {"cookie", "consent", "gdpr", "cmp", "onetrust", "didomi", "usercentrics", "quantcast"}


def clean_html_ads(html: str) -> str:
    """Remove obvious advertising/sponsor/consent DOM nodes from static HTML.

    This is a complementary, conservative pass: nodes are removed only when their
    tag/class/id strongly indicates an ad slot (or a known ad SDK script).
    Trafilatura/readability still perform the main content selection afterwards.
    """
    if not html:
        return html
    try:
        from bs4 import BeautifulSoup
    except Exception:
        return html
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        return html
    removed = 0
    # Remove ad/consent scripts and iframes by host.
    for tag in soup.find_all(["script", "iframe", "ins", "embed", "object"]):
        src = " ".join(str(tag.get(attr, "")) for attr in ("src", "data-src", "id", "class"))
        lower = src.lower()
        if any(host in lower for host in ("doubleclick.net", "googlesyndication", "googleadservices", "taboola", "outbrain", "criteo", "amazon-adsystem", "adsbygoogle")):
            tag.decompose()
            removed += 1
            continue
        if tag.name == "ins" and "adsbygoogle" in lower:
            tag.decompose()
            removed += 1
    # Remove candidate blocks by class/id tokens.
    for tag in soup.find_all(True):
        if getattr(tag, "attrs", None) is None:
            continue
        ident = " ".join(str(tag.get(attr, "")) for attr in ("id", "class")).lower()
        if not ident.strip():
            continue
        tokens = set(re.split(r"[\s_\-]+", ident))
        if tokens & _CONSENT_TOKENS:
            # Consent banners are not ads but are boilerplate; only strip common CMP roots.
            if any(token in ident for token in ("onetrust", "didomi", "usercentrics", "cookie-banner", "consent-banner")):
                tag.decompose()
                removed += 1
                continue
        ad_tokens = {"ad", "ads", "advert", "adverts", "advertisement", "advertisements", "advertising", "sponsor", "sponsored", "promo", "promoted", "dfp", "adsbygoogle", "adslot", "prebid", "taboola", "outbrain", "doubleclick", "criteo", "gpt-ad"}
        if tokens & ad_tokens or any(marker in ident for marker in ("ad-slot", "ad-container", "ad-wrapper", "banner-ad", "google-ad", "sidebar-ad", "sticky-ad", "taboola", "outbrain", "adsbygoogle", "doubleclick")) or _AD_ATTR_RE.search(f" {ident} "):
            # Keep <body>/<html> and main content containers safe.
            if tag.name in {"html", "body", "main", "article"}:
                continue
            tag.decompose()
            removed += 1
    return str(soup)
