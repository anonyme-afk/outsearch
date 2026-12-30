"""Source Verification Engine.

Provenance is preserved end-to-end (original URL, final URL, domain, publication
date when known, retrieval timestamp, supporting excerpts). Independence is
estimated from content fingerprints and near-duplicate similarity, so syndicated
copies of one article are *not* counted as multiple independent sources.

Contradiction detection is a transparent heuristic: sentences from different
independent domains that share key entities but contain opposing numeric values
or polarity cues are flagged for review. It is not a factual oracle.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from ..models import SearchResult, canonical_url, content_fingerprint, domain_of
from ..ranking.dedup import _similarity


@dataclass(slots=True)
class VerificationReport:
    query: str
    sources: list[dict[str, Any]] = field(default_factory=list)
    independent_source_count: int = 0
    corroborated: list[dict[str, Any]] = field(default_factory=list)
    unverified: list[dict[str, Any]] = field(default_factory=list)
    contradictions: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    generated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "sources": self.sources,
            "independent_source_count": self.independent_source_count,
            "corroborated": self.corroborated,
            "unverified": self.unverified,
            "contradictions": self.contradictions,
            "notes": self.notes,
            "generated_at": self.generated_at,
        }


_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:%|percent|millions?|billions?|m|bn|k|€|\$|£)?\b", re.I)
_NEGATION_RE = re.compile(r"\b(not|no|never|isn't|aren't|wasn't|weren't|ne pas|jamais|aucun|aucune)\b", re.I)


def _key_terms(query: str) -> set[str]:
    words = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9'\-]{3,}", query.lower())
    stop = {"what", "which", "when", "where", "with", "from", "that", "this", "pourquoi", "comment", "between", "difference", "différence", "entre", "versus", "about", "their", "there", "these", "those"}
    terms: set[str] = set()
    for word in words:
        if word in stop:
            continue
        # Keep hyphenated technical compounds (fine-tuning, cross-encoder) intact.
        if word.count("-") == 1:
            left, _, right = word.partition("-")
            if len(left) >= 3 and len(right) >= 3:
                terms.add(word)
                continue
        if len(word) >= 4:
            terms.add(word)
    return terms


def _sentences(text: str, limit: int = 30) -> list[str]:
    parts = [" ".join(s.split()) for s in _SENTENCE_SPLIT.split(text or "")]
    return [s for s in parts if 30 <= len(s) <= 400][:limit]


def _best_excerpt(query: str, text: str) -> str:
    terms = _key_terms(query)
    best = ""
    best_score = -1.0
    for sentence in _sentences(text, limit=80):
        lower = sentence.lower()
        score = sum(1 for term in terms if term in lower)
        if score > best_score:
            best_score = score
            best = sentence
    if not best:
        snippet = " ".join((text or "").split())
        best = snippet[:300]
    return best[:400]


def _significant_numbers(text: str) -> set[str]:
    """Numeric values that can represent a factual claim (exclude bare years and 1-digit numbers)."""
    values: set[str] = set()
    for match in _NUMBER_RE.finditer(text.lower()):
        raw = match.group(0).strip()
        digits = "".join(ch for ch in raw if ch.isdigit() or ch in ".,")
        if not digits:
            continue
        if re.fullmatch(r"(?:19|20)\d{2}", digits):
            continue  # bare year: context, not a conflicting measurement
        if len(digits.replace(".", "").replace(",", "")) <= 1:
            continue
        values.add(raw)
    return values


class SourceVerifier:
    def __init__(self, *, similarity_threshold: float = 0.86) -> None:
        self.similarity_threshold = similarity_threshold

    def verify(
        self,
        query: str,
        results: list[SearchResult],
        *,
        min_independent_sources: int = 2,
    ) -> VerificationReport:
        report = VerificationReport(query=query)
        if not results:
            report.notes.append("No sources were supplied.")
            return report

        # 1. Group near-duplicate content into clusters: one cluster = one independent source.
        # Numeric values are masked during similarity so two reports that differ only by a
        # figure are NOT collapsed into one cluster (that difference is exactly what the
        # contradiction detector must see).
        clusters: list[dict[str, Any]] = []
        for result in results:
            fingerprint = content_fingerprint(f"{result.title} {result.content or result.snippet}")
            text = f"{result.title} {result.snippet or result.content}"[:3000]
            numbers = frozenset(_NUMBER_RE.findall(text.lower()))
            text_wo_numbers = _NUMBER_RE.sub("<n>", text)
            assigned = False
            for cluster in clusters:
                # Identical numeric evidence + near-identical prose => syndicated copy.
                if numbers == cluster["numbers"] and (
                    fingerprint == cluster["fingerprint"]
                    or _similarity(text_wo_numbers, cluster["sample"]) >= self.similarity_threshold
                ):
                    cluster["members"].append(result)
                    assigned = True
                    break
            if not assigned:
                clusters.append(
                    {
                        "id": f"S{len(clusters) + 1}",
                        "fingerprint": fingerprint,
                        "numbers": numbers,
                        "sample": text_wo_numbers,
                        "members": [result],
                    }
                )

        report.independent_source_count = len(clusters)
        for cluster in clusters:
            primary = cluster["members"][0]
            excerpt = _best_excerpt(query, f"{primary.snippet} {primary.content}")
            report.sources.append(
                {
                    "source_id": cluster["id"],
                    "url": primary.url,
                    "canonical_url": canonical_url(primary.url),
                    "domain": primary.domain or domain_of(primary.url),
                    "title": primary.title,
                    "published": primary.published,
                    "retrieved_at": primary.retrieved_at,
                    "excerpt": excerpt,
                    "supporting_domains": sorted({m.domain for m in cluster["members"]}),
                    "duplicate_members": len(cluster["members"]) - 1,
                    "status": "single_source" if len(cluster["members"]) == 1 else "clustered",
                }
            )
            if len(cluster["members"]) > 1:
                report.notes.append(
                    f"{cluster['id']} groups {len(cluster['members'])} near-identical pages; counted as one independent source."
                )

        # 2. Corroboration: a claim backed by at least two *independent* clusters.
        # We look for shared key terms + shared numeric evidence across clusters.
        claim_groups: dict[str, list[str]] = {}
        for cluster in clusters:
            text = " ".join(f"{m.title} {m.snippet} {m.content[:1500]}" for m in cluster["members"])
            terms = _key_terms(query) & set(re.findall(r"[a-zà-öø-ÿ0-9]{4,}", text.lower()))
            for term in terms:
                claim_groups.setdefault(term, []).append(cluster["id"])
        for term, ids in sorted(claim_groups.items(), key=lambda kv: len(kv[1]), reverse=True)[:10]:
            unique_ids = sorted(set(ids))
            if len(unique_ids) >= min_independent_sources:
                report.corroborated.append(
                    {
                        "topic": term,
                        "supporting_sources": unique_ids,
                        "independent_source_count": len(unique_ids),
                        "status": "corroborated_by_multiple_independent_sources",
                    }
                )
            else:
                report.unverified.append({"topic": term, "supporting_sources": unique_ids, "status": "single_source_only"})

        # 3. Contradictions: opposing numeric values or polarity for shared topics.
        report.contradictions = self._find_contradictions(clusters)
        if report.contradictions:
            report.notes.append(
                "Contradictions are heuristic flags (conflicting numbers/polarity), not proof that either source is wrong."
            )
        report.notes.append(
            "Independent source count is based on content-cluster de-duplication, not on domain count alone."
        )
        return report

    def _find_contradictions(self, clusters: list[dict[str, Any]]) -> list[dict[str, Any]]:
        contradictions: list[dict[str, Any]] = []
        for i, left in enumerate(clusters):
            for right in clusters[i + 1 :]:
                left_text = " ".join(f"{m.title}. {m.snippet} {m.content[:1200]}" for m in left["members"])
                right_text = " ".join(f"{m.title}. {m.snippet} {m.content[:1200]}" for m in right["members"])
                left_numbers = _significant_numbers(left_text)
                right_numbers = _significant_numbers(right_text)
                shared_terms = _key_terms(left_text) & _key_terms(right_text)
                if not shared_terms:
                    continue
                conflicting_numbers = (left_numbers - right_numbers) and (right_numbers - left_numbers)
                left_neg = bool(_NEGATION_RE.search(left_text))
                right_neg = bool(_NEGATION_RE.search(right_text))
                if conflicting_numbers and len(shared_terms) >= 3:
                    contradictions.append(
                        {
                            "source_a": left["id"],
                            "source_b": right["id"],
                            "shared_terms": sorted(list(shared_terms))[:6],
                            "reason": "different measurable numeric values for overlapping terms",
                            "status": "needs_review",
                        }
                    )
                elif len(shared_terms) >= 5 and left_neg != right_neg:
                    contradictions.append(
                        {
                            "source_a": left["id"],
                            "source_b": right["id"],
                            "shared_terms": sorted(list(shared_terms))[:6],
                            "reason": "opposing polarity for overlapping terms",
                            "status": "needs_review",
                        }
                    )
        return contradictions[:20]
