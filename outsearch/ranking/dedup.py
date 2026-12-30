"""Near-duplicate and exact-duplicate result detection.

Pipeline (all stages are O(n) or bounded):

1. **Exact keys** — canonical URL and content fingerprint.
2. **Cheap pre-filter** — token-set Jaccard similarity; candidates below a low
   gate are skipped without running SequenceMatcher.
3. **Shingle index** — kept items are indexed by token bigrams; a candidate is
   only compared against items sharing a bigram (capped to the most recent
   ``MAX_CANDIDATES`` to keep worst-case time bounded).
4. **Exact similarity** — SequenceMatcher (threshold) and optional hashing
   embedding cosine. The Rust extension, when built, accelerates the pairwise
   n-gram gate on the small candidate set.

Numeric values in the *content* (not the title) are compared: two pages that
differ only by a figure (version, price, count) are distinct facts, not copies.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from ..models import SearchResult, canonical_url, content_fingerprint
from ..rust_accel import dedupe_indices as _accel_dedupe
from .dense import cosine_similarity, embed_text

# Character-class based (no backslash escapes) to stay robust across platforms.
_NUMERIC_RE = re.compile(r"(?:^|[^0-9.])([0-9]+(?:[.,][0-9]+)?)(?:$|[^0-9.])")
_MAX_CANDIDATES = 24
_TOKEN_JACCARD_GATE = 0.35


def _numbers(text: str) -> frozenset[str]:
    return frozenset(_NUMERIC_RE.findall(text or ""))


def _tokens(text: str) -> set[str]:
    return set((text or "").lower().split())


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a[:4000], b[:4000], autojunk=False).ratio()


def _bigrams(text: str) -> set[str]:
    words = text.lower().split()
    if len(words) < 2:
        return {text.lower().strip()} if text.strip() else set()
    return {f"{words[i]} {words[i + 1]}" for i in range(len(words) - 1)}


def _rust_gate(text: str, candidates: list[SearchResult]) -> bool:
    """Conservative Rust n-gram gate over the candidate subset."""
    try:
        if not candidates or len(text) < 160:
            return True
        texts = [text] + [f"{c.title} {c.snippet or c.content}"[:3000] for c in candidates]
        keep = _accel_dedupe(texts, threshold=0.30, ngram=3)
        return len(keep) < len(texts)
    except Exception:
        return True


def deduplicate_results(
    results: list[SearchResult],
    *,
    similarity_threshold: float = 0.88,
    use_embeddings: bool = True,
) -> tuple[list[SearchResult], int]:
    """Return (deduplicated results, removed_count). Keeps the highest-scored copy."""
    ordered = sorted(results, key=lambda r: r.score, reverse=True)
    kept: list[SearchResult] = []
    kept_tokens: list[set[str]] = []
    kept_numbers: list[frozenset[str]] = []
    seen_urls: set[str] = set()
    seen_fingerprints: set[str] = set()
    shingle_index: dict[str, list[int]] = {}
    removed = 0
    for candidate in ordered:
        canonical = canonical_url(candidate.url)
        if canonical in seen_urls:
            removed += 1
            continue
        content_text = (candidate.content or candidate.snippet or "")[:3000]
        fingerprint = content_fingerprint(f"{candidate.title} {candidate.content or candidate.snippet}")
        if fingerprint in seen_fingerprints:
            removed += 1
            continue
        text = f"{candidate.title} {candidate.snippet or candidate.content}"[:3000]
        tokens = _tokens(text)
        content_numbers = _numbers(content_text)

        # Candidate generation through the bigram index, capped and deduplicated.
        hits: set[int] = set()
        for gram in _bigrams(text):
            bucket = shingle_index.get(gram)
            if bucket:
                hits.update(bucket[-_MAX_CANDIDATES:])
        if not hits and len(text.split()) < 2:
            hits.update(range(max(0, len(kept) - _MAX_CANDIDATES), len(kept)))
        candidate_indices = sorted(hits)[:_MAX_CANDIDATES]

        # Cheap Jaccard gate: skip clearly dissimilar candidates before SequenceMatcher.
        candidate_indices = [
            index for index in candidate_indices
            if _jaccard(tokens, kept_tokens[index]) >= _TOKEN_JACCARD_GATE
        ]
        if candidate_indices and not _rust_gate(text, [kept[i] for i in candidate_indices]):
            candidate_indices = []

        duplicate = False
        for index in candidate_indices:
            # Different numbers in the content = distinct facts (versions, prices).
            if content_numbers != kept_numbers[index]:
                continue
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
        kept_tokens.append(tokens)
        kept_numbers.append(content_numbers)
        new_index = len(kept) - 1
        for gram in _bigrams(text):
            bucket = shingle_index.setdefault(gram, [])
            bucket.append(new_index)
            if len(bucket) > 200:  # bound memory for very common bigrams
                del bucket[:100]
    return kept, removed
