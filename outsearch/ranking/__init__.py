"""Search intelligence: BM25, dense, RRF, freshness, source quality, diversity."""

from .dedup import deduplicate_results
from .hybrid import HybridRanker, RankedItem, bm25_scores, dense_scores, reciprocal_rank_fusion

__all__ = [
    "HybridRanker",
    "RankedItem",
    "bm25_scores",
    "dense_scores",
    "reciprocal_rank_fusion",
    "deduplicate_results",
]
