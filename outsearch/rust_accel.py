"""Optional Rust acceleration with transparent pure-Python fallback.

The Rust extension (``outsearch_core``, built from ``rust/outsearch_core`` with
PyO3/maturin) accelerates pure data-processing functions only:

* :func:`bm25_scores` — ranking math
* :func:`dedupe_indices` — near-duplicate pre-filter (n-gram Jaccard)
* :func:`clean_html` — tag/script stripping before extraction
* :func:`chunk_text` — indexing chunker

Everything network-facing, async, MCP and orchestration stays in Python. If the
extension is missing or raises, every function falls back to the Python
implementation, so behaviour is identical (only slower).

Disable explicitly with ``OUTSEARCH_DISABLE_RUST=1``.
"""

from __future__ import annotations

import os
from typing import Any

_RUST: Any | None = None
_RUST_ERROR: str | None = None
if not os.environ.get("OUTSEARCH_DISABLE_RUST"):
    try:  # pragma: no cover - exercised only when the wheel is installed
        import outsearch_core as _RUST  # type: ignore
    except Exception as exc:  # pragma: no cover
        _RUST = None
        _RUST_ERROR = f"{type(exc).__name__}: {exc}"


def backend() -> dict[str, Any]:
    """Describe the active backend (used by `outsearch doctor` and benchmarks)."""
    return {
        "rust": _RUST is not None,
        "module": getattr(_RUST, "__name__", None) if _RUST is not None else None,
        "error": _RUST_ERROR,
        "disable_env": bool(os.environ.get("OUTSEARCH_DISABLE_RUST")),
    }


def available() -> bool:
    return _RUST is not None


def bm25_scores(query: str, documents: list[str], *, k1: float = 1.2, b: float = 0.75) -> list[float]:
    if _RUST is not None:
        try:
            return list(_RUST.bm25_scores(query, documents, k1, b))
        except Exception:
            pass
    from .ranking.bm25 import bm25_scores as _py_bm25

    return _py_bm25(query, documents, k1=k1, b=b)


def dedupe_indices(texts: list[str], *, threshold: float = 0.88, ngram: int = 4) -> list[int]:
    """Return indices to keep (first occurrence of each near-duplicate group)."""
    if _RUST is not None:
        try:
            return list(_RUST.dedupe_indices(texts, threshold, ngram))
        except Exception:
            pass
    # Python fallback: character n-gram Jaccard, same semantics as the Rust path.
    def grams(text: str) -> set[str]:
        chars = text.lower()
        if len(chars) < ngram:
            return {chars}
        return {chars[i : i + ngram] for i in range(len(chars) - ngram + 1)}

    kept: list[int] = []
    kept_sets: list[set[str]] = []
    for index, text in enumerate(texts):
        normalized = " ".join(text.split()).lower()
        current = grams(normalized)
        duplicate = False
        for existing in kept_sets:
            union = current | existing
            if union and len(current & existing) / len(union) >= threshold:
                duplicate = True
                break
        if not duplicate:
            kept.append(index)
            kept_sets.append(current)
    return kept


def clean_html(html: str) -> str:
    if _RUST is not None:
        try:
            return str(_RUST.clean_html(html))
        except Exception:
            pass
    from .extraction.extractor import markdown_to_text

    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "lxml")
        for tag in soup(["script", "style", "noscript", "template", "svg", "canvas", "iframe"]):
            tag.decompose()
        return markdown_to_text(soup.get_text("\n", strip=True))
    except Exception:
        return html


def chunk_text(text: str, *, max_chars: int = 1800, overlap: int = 200) -> list[str]:
    if _RUST is not None:
        try:
            return list(_RUST.chunk_text(text, max_chars, overlap))
        except Exception:
            pass
    from .indexing.semantic import chunk_text as _py_chunk

    return _py_chunk(text, max_chars=max_chars, overlap=overlap)


__all__ = ["available", "backend", "bm25_scores", "dedupe_indices", "clean_html", "chunk_text"]
