"""Heuristic source-quality and freshness signals.

These are transparent, bounded *heuristics* (0..1) derived from observable
properties, not claims of factual reliability or calibrated probabilities.
"""

from __future__ import annotations

import datetime as dt
import re
from urllib.parse import urlsplit

# Transparent, editable priors. A score is a heuristic prior, never a truth claim.
_DOMAIN_PRIORS: dict[str, float] = {
    "wikipedia.org": 0.90,
    "arxiv.org": 0.90,
    "github.com": 0.86,
    "docs.python.org": 0.92,
    "developer.mozilla.org": 0.92,
    "python.org": 0.90,
    "readthedocs.io": 0.84,
    "stackoverflow.com": 0.80,
    "nature.com": 0.90,
    "science.org": 0.90,
    "ieee.org": 0.88,
    "acm.org": 0.88,
    "reuters.com": 0.86,
    "apnews.com": 0.86,
    "bbc.com": 0.84,
    "bbc.co.uk": 0.84,
    "nytimes.com": 0.80,
    "theguardian.com": 0.80,
    "lemonde.fr": 0.82,
    "insee.fr": 0.88,
    "europa.eu": 0.86,
    "gouv.fr": 0.86,
    "nih.gov": 0.90,
    "who.int": 0.88,
    "reddit.com": 0.45,
    "medium.com": 0.50,
    "substack.com": 0.50,
    "quora.com": 0.40,
    "pinterest.com": 0.30,
    "facebook.com": 0.25,
    "tiktok.com": 0.20,
}

_TLD_PRIORS = {
    ".gov": 0.84,
    ".edu": 0.82,
    ".org": 0.62,
    ".int": 0.82,
    ".io": 0.55,
    ".dev": 0.60,
    ".com": 0.50,
    ".net": 0.48,
    ".info": 0.42,
    ".biz": 0.35,
}


def source_quality(domain: str, url: str = "") -> float:
    domain = (domain or "").lower()
    if not domain:
        return 0.35
    for known, score in _DOMAIN_PRIORS.items():
        if domain == known or domain.endswith("." + known):
            return score
    for tld, score in _TLD_PRIORS.items():
        if domain.endswith(tld):
            return score
    return 0.50


_DATE_PATTERNS = (
    re.compile(r"(20\d{2})-(\d{2})-(\d{2})"),
    re.compile(r"(20\d{2})/(\d{2})/(\d{2})"),
)


def parse_date(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    text = str(value).strip()
    # ISO-8601 first.
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    for pattern in _DATE_PATTERNS:
        match = pattern.search(text)
        if match:
            try:
                return dt.datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                continue
    # Unix timestamps (seconds or milliseconds).
    if text.isdigit():
        try:
            number = int(text)
            if number > 10**12:
                number //= 1000
            return dt.datetime.fromtimestamp(number, tz=dt.timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    return None


def freshness_score(published: str | None, *, now: dt.datetime | None = None, half_life_days: float = 365.0) -> float:
    """Exponential decay in [0, 1]. Unknown dates get a neutral 0.5."""
    date = parse_date(published)
    if date is None:
        return 0.5
    now = now or dt.datetime.now(tz=dt.timezone.utc)
    if date.tzinfo is None:
        date = date.replace(tzinfo=dt.timezone.utc)
    age_days = max(0.0, (now - date).total_seconds() / 86400.0)
    return max(0.0, min(1.0, 0.5 ** (age_days / max(1.0, half_life_days))))


def url_depth(url: str) -> int:
    try:
        path = urlsplit(url).path
    except ValueError:
        return 0
    return len([p for p in path.split("/") if p])
