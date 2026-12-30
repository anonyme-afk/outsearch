"""Benchmark metrics implemented from first principles.

Relevance is graded as:
* 2 = result domain is an expected domain AND its text contains an expected term;
* 1 = domain OR term matches;
* 0 = neither.
Documented explicitly so the numbers are interpretable and reproducible.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


def grade(result: dict[str, Any], expected_domains: list[str], expected_terms: list[str]) -> int:
    domain = str(result.get("domain") or "").lower()
    text = f"{result.get('title', '')} {result.get('snippet', '')} {result.get('content', '')} {result.get('url', '')}".lower()
    domain_match = any(domain == d.lower() or domain.endswith("." + d.lower()) for d in expected_domains)
    term_match = any(term.lower() in text for term in expected_terms)
    if domain_match and term_match:
        return 2
    if domain_match or term_match:
        return 1
    return 0


def relevance_labels(results: list[dict[str, Any]], expected_domains: list[str], expected_terms: list[str]) -> list[int]:
    return [grade(result, expected_domains, expected_terms) for result in results]


def dcg(gains: list[float]) -> float:
    return sum(gain / math.log2(index + 2) for index, gain in enumerate(gains))


def ndcg_at_k(results: list[dict[str, Any]], expected_domains: list[str], expected_terms: list[str], k: int = 10) -> float:
    labels = relevance_labels(results[:k], expected_domains, expected_terms)
    if not labels:
        return 0.0
    ideal = sorted(labels, reverse=True)
    idcg = dcg([float(g) for g in ideal])
    if idcg == 0:
        return 0.0
    return dcg([float(g) for g in labels]) / idcg


def recall_at_k(results: list[dict[str, Any]], expected_domains: list[str], expected_terms: list[str], k: int = 10) -> float:
    """Fraction of expected domains covered by the top-k results."""
    if not expected_domains:
        return 0.0
    top = results[:k]
    covered = 0
    for domain in expected_domains:
        d = domain.lower()
        if any(
            (str(r.get("domain") or "").lower() == d or str(r.get("domain") or "").lower().endswith("." + d))
            for r in top
        ):
            covered += 1
    return covered / len(expected_domains)


def precision_at_k(results: list[dict[str, Any]], expected_domains: list[str], expected_terms: list[str], k: int = 10) -> float:
    top = results[:k]
    if not top:
        return 0.0
    relevant = sum(1 for label in relevance_labels(top, expected_domains, expected_terms) if label > 0)
    return relevant / len(top)


def mrr(results: list[dict[str, Any]], expected_domains: list[str], expected_terms: list[str]) -> float:
    for index, result in enumerate(results, start=1):
        if grade(result, expected_domains, expected_terms) > 0:
            return 1.0 / index
    return 0.0


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * (p / 100.0)
    lower = int(math.floor(rank))
    upper = int(math.ceil(rank))
    if lower == upper:
        return ordered[lower]
    weight = rank - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


@dataclass(slots=True)
class QueryScore:
    query_id: str
    query_type: str
    recall: float
    precision: float
    ndcg: float
    mrr: float
    latency_ms: float
    result_count: int
    duplicate_ratio: float
    domain_diversity: int
    errors: int


def summarize(scores: list[QueryScore]) -> dict[str, Any]:
    if not scores:
        return {"count": 0}
    latencies = [s.latency_ms for s in scores]
    return {
        "count": len(scores),
        "recall_at_10": round(sum(s.recall for s in scores) / len(scores), 4),
        "precision_at_10": round(sum(s.precision for s in scores) / len(scores), 4),
        "ndcg_at_10": round(sum(s.ndcg for s in scores) / len(scores), 4),
        "mrr": round(sum(s.mrr for s in scores) / len(scores), 4),
        "latency_ms": {
            "mean": round(sum(latencies) / len(latencies), 1),
            "p50": round(percentile(latencies, 50), 1),
            "p95": round(percentile(latencies, 95), 1),
            "max": round(max(latencies), 1),
        },
        "avg_duplicate_ratio": round(sum(s.duplicate_ratio for s in scores) / len(scores), 4),
        "avg_domain_diversity": round(sum(s.domain_diversity for s in scores) / len(scores), 2),
        "total_errors": sum(s.errors for s in scores),
    }
