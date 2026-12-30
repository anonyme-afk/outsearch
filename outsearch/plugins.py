"""Optional capability detection (Core + Plugins).

The core (HTTP, HTML parsing, BM25, MCP server) works with the base install.
Heavier capabilities are optional extras:

* ``outsearch[browser]`` — Playwright/Chromium for JavaScript rendering.
* ``outsearch[pdf]``     — pypdf for PDF extraction.
* ``outsearch[vector]``  — semantic embeddings (optional model backends).
* ``outsearch[crawl]``   — deep crawling (uses only core modules today; extra kept
  for future browser-backed crawling).

Each capability is probed at call time so a missing extra disables *only* that
feature with an explicit message, instead of crashing the server.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Capability:
    name: str
    module: str
    extra: str
    description: str
    available: bool


def _has(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def capabilities() -> dict[str, Capability]:
    return {
        "browser": Capability(
            "browser", "playwright", "browser",
            "JavaScript rendering via Playwright/Chromium",
            _has("playwright"),
        ),
        "pdf": Capability(
            "pdf", "pypdf", "pdf",
            "PDF text extraction via pypdf",
            _has("pypdf"),
        ),
        "html": Capability(
            "html", "trafilatura", "core",
            "Main-content HTML extraction via Trafilatura",
            _has("trafilatura"),
        ),
        "markdown": Capability(
            "markdown", "markdownify", "core",
            "HTML-to-Markdown conversion",
            _has("markdownify"),
        ),
        "vector": Capability(
            "vector", "numpy", "vector",
            "Semantic vector backend (numpy available)",
            _has("numpy"),
        ),
        "server": Capability(
            "server", "uvicorn", "server",
            "HTTP streamable transport via uvicorn",
            _has("uvicorn"),
        ),
    }


def require(name: str) -> Capability:
    """Return the capability or raise a clear, actionable error."""
    caps = capabilities()
    capability = caps.get(name)
    if capability is None:
        from ..errors import OutsearchError

        raise OutsearchError(f"Unknown capability: {name}")
    if not capability.available:
        from ..errors import OutsearchError

        raise OutsearchError(
            f"Optional capability '{name}' is not installed. "
            f"Install it with: pip install 'outsearch[{capability.extra}]'",
            detail=capability.description,
        )
    return capability


def is_available(name: str) -> bool:
    capability = capabilities().get(name)
    return bool(capability and capability.available)


def summary() -> dict[str, dict[str, object]]:
    return {
        name: {
            "available": cap.available,
            "extra": cap.extra,
            "description": cap.description,
            "install": f"pip install 'outsearch[{cap.extra}]'" if not cap.available and cap.extra != "core" else None,
        }
        for name, cap in capabilities().items()
    }
