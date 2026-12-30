"""Lightweight Readability-style main-content scoring using lxml/BeautifulSoup.

Used as a fallback when Trafilatura returns too little text, and as a second
opinion for choosing the densest content block.
"""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

_BOILERPLATE_TAGS = {"script", "style", "noscript", "template", "svg", "canvas", "iframe", "nav", "footer", "header", "aside", "form", "button", "select"}
_POSITIVE_RE = re.compile(r"(article|body|content|entry|main|page|post|text|blog|story)", re.I)
_NEGATIVE_RE = re.compile(r"(comment|combx|contact|footer|header|menu|meta|outbrain|promo|related|scroll|share|shoutbox|sidebar|social|sponsor|advert|breadcrumb|pagination)", re.I)


def _text_len(tag: Tag) -> int:
    return len(" ".join(tag.get_text(" ", strip=True).split()))


def _link_density(tag: Tag) -> float:
    total = max(1, _text_len(tag))
    link_chars = sum(_text_len(a) for a in tag.find_all("a"))
    return min(1.0, link_chars / total)


def _class_weight(tag: Tag) -> float:
    weight = 0.0
    ident = " ".join([str(tag.get("id", "")), " ".join(tag.get("class", []))])
    if ident:
        if _POSITIVE_RE.search(ident):
            weight += 25
        if _NEGATIVE_RE.search(ident):
            weight -= 25
    return weight


def score_candidates(soup: BeautifulSoup) -> list[tuple[float, Tag]]:
    candidates: dict[int, list] = {}
    for paragraph in soup.find_all(["p", "pre", "blockquote", "li", "td"]):
        text = paragraph.get_text(" ", strip=True)
        if len(text) < 25:
            continue
        parent = paragraph.parent
        if parent is None:
            continue
        parent_score = 1.0 + text.count(",") + min(len(text) / 100.0, 3.0)
        entry = candidates.setdefault(id(parent), [0.0, parent])
        entry[0] += parent_score
        grand = parent.parent
        if grand is not None and grand.name not in {"html", "body"}:
            gentry = candidates.setdefault(id(grand), [0.0, grand])
            gentry[0] += parent_score / 2.0
    scored: list[tuple[float, Tag]] = []
    for score, tag in candidates.values():
        if not isinstance(tag, Tag):
            continue
        adjusted = score * (1.0 - _link_density(tag)) + _class_weight(tag)
        adjusted *= min(1.0, max(0.1, _text_len(tag) / 800.0))
        scored.append((adjusted, tag))
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored


def extract_main_html(html: str) -> tuple[str, str]:
    """Return (title, main_html) for the best content block."""
    soup = BeautifulSoup(html, "lxml")
    title = ""
    if soup.title and soup.title.string:
        title = " ".join(soup.title.string.split())
    elif soup.find("h1"):
        title = " ".join(soup.find("h1").get_text(" ", strip=True).split())
    for tag in soup(_BOILERPLATE_TAGS):
        tag.decompose()
    candidates = score_candidates(soup)
    main = candidates[0][1] if candidates and candidates[0][0] > 0 else (soup.body or soup)
    return title, str(main)


def extract_main_text(html: str) -> tuple[str, str]:
    title, main_html = extract_main_html(html)
    fragment = BeautifulSoup(main_html, "lxml")
    for tag in fragment(["script", "style", "noscript"]):
        tag.decompose()
    text = "\n".join(line.strip() for line in fragment.get_text("\n", strip=True).splitlines() if line.strip())
    return title, text
