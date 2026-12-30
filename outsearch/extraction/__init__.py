"""Deep extraction engine: HTML, JavaScript pages, PDF, JSON, Markdown, plain text."""

from .extractor import Extractor, extract_html_static

__all__ = ["Extractor", "extract_html_static"]
