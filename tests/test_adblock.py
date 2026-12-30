"""Tests for ad/tracker filtering, anti-adblock detection and HTML cleanup."""

import pytest

from outsearch.security.adblock import (
    AdFilter,
    clean_html_ads,
    is_anti_adblock_page,
    looks_blocked,
)


def test_filter_blocks_ads_and_honours_exceptions() -> None:
    adfilter = AdFilter(
        [
            "||doubleclick.net^",
            "||googlesyndication.com^$script",
            "@@||example.com/allowed^",
            "/banner[0-9]+/",
        ]
    )
    assert adfilter.should_block("https://ads.doubleclick.net/ad.js", "script")
    assert adfilter.should_block("https://pagead2.googlesyndication.com/pagead/js", "script")
    # Exception wins.
    assert not adfilter.should_block("https://example.com/allowed/banner1.png", "image")
    # Regex rule.
    assert adfilter.should_block("https://cdn.example.org/banner42/x.js", "script")
    # Unrelated request passes.
    assert not adfilter.should_block("https://example.com/app.css", "stylesheet")
    assert adfilter.stats.blocked >= 3


def test_filter_resource_type_scoping() -> None:
    adfilter = AdFilter(["||tracker.example^$image"])
    assert adfilter.should_block("https://tracker.example/pixel.gif", "image")
    assert not adfilter.should_block("https://tracker.example/lib.js", "script")


def test_anti_adblock_detection() -> None:
    assert is_anti_adblock_page("Please disable your adblocker to continue reading.")
    assert is_anti_adblock_page("Adblock detected. Turn off your ad blocker.")
    assert not is_anti_adblock_page("A normal article about retrieval systems.")


def test_looks_blocked() -> None:
    assert looks_blocked("", status=200)
    assert looks_blocked("short", status=200)
    assert looks_blocked("This page requires JavaScript.", status=403)
    normal = "A sufficiently long and normal article about retrieval systems and ranking methods. " * 4
    assert not looks_blocked(normal, status=200)


def test_clean_html_ads_removes_ad_nodes_but_keeps_content() -> None:
    html = """
    <html><body>
      <div class="ad-slot sponsored"><a href="https://ads.example">Buy now</a></div>
      <div id="taboola-widget">Sponsored stories</div>
      <article><h1>Real content</h1><p>This is the actual article body about search engines.</p></article>
      <div id="onetrust-consent-sdk">We value your privacy</div>
    </body></html>
    """
    cleaned = clean_html_ads(html)
    assert "Real content" in cleaned
    assert "taboola-widget" not in cleaned
    assert "ad-slot" not in cleaned
    assert "Buy now" not in cleaned


def test_clean_html_ads_keeps_main_article_even_if_class_contains_ad_token() -> None:
    html = '<html><body><main class="ad-main"><p>Important content</p></main></body></html>'
    cleaned = clean_html_ads(html)
    assert "Important content" in cleaned
