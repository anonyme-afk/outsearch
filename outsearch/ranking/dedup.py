"""Near-duplicate and exact-duplicate result detection."""

from __future__ import annotations

from difflib import SequenceMatcher

from ..models import SearchResult, canonical_url, content_fingerprint
from .dense import cosine_similarity, embed_text


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    # Fast exact-ish check on shingles before the more expensive ratio.
    ratio = SequenceMatcher(None, a[:4000], b[:4000], autojunk=False).ratio()
    return ratio


def deduplicate_results(
    results: list[SearchResult],
    *,
    similarity_threshold: float = 0.88,
    use_embeddings: bool = True,
) -> tuple[list[SearchResult], int]:
    """Return (deduplicated results, removed_count). Keeps the highest-scored copy."""
    ordered = sorted(results, key=lambda r: r.score, reverse=True)
    kept: list[SearchResult] = []
    seen_urls: set[str] = set()
    seen_fingerprints: set[str] = set()
    removed = 0
    # Bucket kept texts by their first 4-token shingle so near-duplicate checks
    # only compare against plausible candidates instead of the whole list.
    buckets: dict[str, list[int]] = {}
    for candidate in ordered:
        canonical = canonical_url(candidate.url)
        if canonical in seen_urls:
            removed += 1
            continue
        fingerprint = content_fingerprint(f"{candidate.title} {candidate.content or candidate.snippet}")
        if fingerprint in seen_fingerprints:
            removed += 1
            continue
        text = f"{candidate.title} {candidate.snippet or candidate.content}"[:3000]
        words = text.lower().split()[:4]
        key = " ".join(words)
        duplicate = False
        candidate_indices = buckets.get(key, [])
        for index in candidate_indices:
            existing = kept[index]
            existing_text = f"{existing.title} {existing.snippet or existing.content}"[:3000]
            if _similarity(text, existing_text) >= similarity_threshold:
                duplicate = True
                break
            if use_embeddings and len(text) > 40 and len(existing_text) > 40:
                sim = cosine_similarity(embed_text(text, 128), embed_text(existing_text, 128))
                if sim >= max(0.95, similarity_threshold + 0.05):
                    duplicate = True
                    break
        if duplicate:
            removed += 1
            continue
        seen_urls.add(canonical)
        seen_fingerprints.add(fingerprint)
        kept.append(candidate)
        buckets.setdefault(key, []).append(len(kept) - 1)
    return kept, removed
