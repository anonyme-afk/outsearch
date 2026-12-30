"""Extraction-quality metrics used by the benchmark harness.

These complement ranking metrics (nDCG, MRR, Recall) with content-level checks:

* **useful_text_ratio** — share of the Markdown that is prose, vs URL/markup
  noise. Low values indicate extraction that kept navigation or boilerplate.
* **noise_ratio** — inverse of the above, computed on URL density.
* **truncation_rate** — fraction of pages that hit ``truncated`` or the
  ``max_chars`` budget (signals content loss).
* **token_budget_respected** — whether the LLM context stayed within its budget.
* **term_recall** — share of expected terms present in the extracted text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_URL_RE = re.compile(r"https?://\S+")
_HTML_RE = re.compile(r"<[^>]+>")
_MD_NOISE_RE = re.compile(r"^[\[!]\(.*?\)|^[-*|]\s*$", re.M)


def useful_text_ratio(markdown: str) -> float:
    """Prose share of a Markdown document (0..1). 1.0 = no URL/markup noise."""
    if not markdown:
        return 0.0
    total = len(markdown)
    url_chars = sum(len(m.group(0)) for m in _URL_RE.finditer(markdown))
    html_chars = sum(len(m.group(0)) for m in _HTML_RE.finditer(markdown))
    noise_chars = sum(len(m.group(0)) for m in _MD_NOISE_RE.finditer(markdown))
    noise = min(total, url_chars + html_chars + noise_chars)
    return max(0.0, 1.0 - noise / max(1, total))


def term_recall(text: str, expected_terms: list[str]) -> float:
    if not expected_terms:
        return 0.0
    lower = (text or "").lower()
    hits = sum(1 for term in expected_terms if term.lower() in lower)
    return hits / len(expected_terms)


@dataclass(slots=True)
class ExtractionScore:
    url: str
    terms: list[str]
    term_recall: float
    useful_text_ratio: float
    noise_ratio: float
    chars: int
    truncated: bool
    limit_hit: bool
    token_estimate: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "term_recall": round(self.term_recall, 4),
            "useful_text_ratio": round(self.useful_text_ratio, 4),
            "noise_ratio": round(self.noise_ratio, 4),
            "chars": self.chars,
            "truncated": self.truncated,
            "limit_hit": self.limit_hit,
            "token_estimate": self.token_estimate,
        }


def score_extraction(
    url: str,
    markdown: str,
    *,
    expected_terms: list[str],
    max_chars: int,
    truncated: bool = False,
    token_estimate: int = 0,
) -> ExtractionScore:
    ratio = useful_text_ratio(markdown)
    return ExtractionScore(
        url=url,
        terms=list(expected_terms),
        term_recall=term_recall(markdown, expected_terms),
        useful_text_ratio=ratio,
        noise_ratio=1.0 - ratio,
        chars=len(markdown or ""),
        truncated=bool(truncated),
        limit_hit=bool(max_chars and len(markdown or "") >= max_chars * 0.98),
        token_estimate=token_estimate,
    )


def budget_respected(token_estimate: int, max_tokens: int) -> bool:
    return 0 <= token_estimate <= max_tokens * 1.02
