"""Configurable hybrid ranker.

The final score is an explicit weighted combination of observable signals:

    score = w_bm25 * bm25_norm
          + w_dense * dense_norm
          + w_freshness * freshness
          + w_source * source_quality
          + w_diversity * diversity_bonus
          + provider_consensus * rrf_norm

Weights are configuration values, evaluated in ``benchmarks``. The score is a
ranking heuristic, not a calibrated probability. Duplicate results are merged
before scoring, and a greedy MMR-style pass penalises repeated domains.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import RankingConfig
from ..models import SearchResult
from ..rust_accel import bm25_scores
from .dedup import deduplicate_results
from .dense import dense_scores
from .fusion import minmax, reciprocal_rank_fusion
from .source_quality import freshness_score, source_quality


@dataclass(slots=True)
class RankedItem:
    result: SearchResult
    score: float
    signals: dict[str, float] = field(default_factory=dict)


class HybridRanker:
    def __init__(self, config: RankingConfig | None = None) -> None:
        self.config = config or RankingConfig()

    def rank(
        self,
        query: str,
        results: list[SearchResult],
        *,
        expanded_queries: list[str] | None = None,
        deduplicate: bool = True,
        diversity: bool = True,
    ) -> tuple[list[SearchResult], dict[str, float]]:
        """Return ranked results and aggregate stats."""
        cfg = self.config
        candidates = [r for r in results if r.url]
        if not candidates:
            return [], {"duplicates_removed": 0, "input_count": 0, "output_count": 0}
        # Pre-dedup: keep best raw score by URL canonical form, merge providers.
        pre = self._merge_by_url(candidates)
        if deduplicate:
            pre, removed = deduplicate_results(pre, similarity_threshold=cfg.dedup_similarity)
        else:
            removed = 0

        docs = [f"{r.title}\n{r.snippet}\n{r.content[:2000]}" for r in pre]
        bm = bm25_scores(query, docs, k1=cfg.bm25_k1, b=cfg.bm25_b)
        dn = dense_scores(query, docs, dimensions=cfg.dense_dimensions)
        bm_n = minmax(bm)
        dn_n = minmax(dn)

        # RRF across per-provider rankings (as proxies for independent retrieval lists).
        provider_rankings: dict[str, list[tuple[float, str]]] = {}
        for idx, result in enumerate(pre):
            provider_rankings.setdefault(result.provider or "unknown", []).append((bm[idx] + max(0.0, dn[idx]), str(idx)))
        rankings = [
            [item_id for _, item_id in sorted(entries, key=lambda x: x[0], reverse=True)]
            for entries in provider_rankings.values()
        ]
        # Also fuse the original ranking order.
        rankings.append([str(i) for i in sorted(range(len(pre)), key=lambda i: bm[i] + max(0.0, dn[i]), reverse=True)])
        rrf = reciprocal_rank_fusion(rankings, k=cfg.rrf_k)
        rrf_values = [rrf.get(str(i), 0.0) for i in range(len(pre))]
        rrf_n = minmax(rrf_values)

        # Diversity: count of distinct providers covering the same canonical URL.
        provider_support: dict[str, int] = {}
        for result in pre:
            provider_support[result.provider or "unknown"] = provider_support.get(result.provider or "unknown", 0) + 1

        for idx, result in enumerate(pre):
            fresh = freshness_score(result.published)
            source = source_quality(result.domain, result.url)
            # Consensus: how many distinct providers returned this URL (capped).
            consensus = min(1.0, len(result.metadata.get("also_from", [])) / 3.0) if result.metadata.get("also_from") else 0.0
            result.signals = {
                "bm25": bm_n[idx],
                "dense": max(0.0, dn_n[idx]),
                "freshness": fresh,
                "source_quality": source,
                "rrf": rrf_n[idx],
                "provider_consensus": consensus,
            }
            base = (
                cfg.w_bm25 * bm_n[idx]
                + cfg.w_dense * max(0.0, dn_n[idx])
                + cfg.w_freshness * fresh
                + cfg.w_source * source
                + 0.08 * rrf_n[idx]
                + 0.05 * consensus
            )
            result.score = base
            result.raw_score = base
            result.signals["base_score"] = base

        # Domain diversity pass: penalise repeated domains while preserving relevance.
        if diversity:
            self._apply_diversity(pre)
        pre.sort(key=lambda r: r.score, reverse=True)
        stats = {
            "input_count": len(results),
            "deduplicated_count": len(pre),
            "duplicates_removed": removed,
            "distinct_domains": len({r.domain for r in pre}),
            "distinct_providers": len({r.provider for r in pre}),
        }
        return pre, stats

    def _merge_by_url(self, results: list[SearchResult]) -> list[SearchResult]:
        from ..models import canonical_url

        merged: dict[str, SearchResult] = {}
        for result in results:
            key = canonical_url(result.url)
            existing = merged.get(key)
            if existing is None:
                merged[key] = result
                continue
            # Keep the richer snippet/content, remember all providers.
            if len(result.snippet) > len(existing.snippet):
                existing.snippet = result.snippet
            if len(result.content) > len(existing.content):
                existing.content = result.content
            providers = set(existing.metadata.get("also_from", []))
            if existing.provider and existing.provider != result.provider:
                providers.add(result.provider)
            if result.provider:
                providers.add(result.provider)
            existing.metadata["also_from"] = sorted(providers)
            existing.raw_score = max(existing.raw_score, result.raw_score)
        return list(merged.values())

    def _apply_diversity(self, results: list[SearchResult]) -> None:
        cfg = self.config
        domain_counts: dict[str, int] = {}
        for result in sorted(results, key=lambda r: r.score, reverse=True):
            count = domain_counts.get(result.domain, 0)
            if count > 0:
                penalty = cfg.w_diversity * min(1.0, count / 3.0)
                result.score = max(0.0, result.score - penalty)
                result.signals["diversity_penalty"] = penalty
            domain_counts[result.domain] = count + 1
