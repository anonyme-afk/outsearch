"""Deterministic, dependency-free hashing embeddings for semantic similarity.

This is not a neural model. It is a reproducible baseline that gives useful
lexical-semantic matching on mixed corpora without downloading a model. The
engine can be swapped to BGE-M3 or any sentence-transformers model when the
optional ``sentence-transformers`` package and model weights are installed.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?", re.I)
_STOP = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the to was were will with this these those".split()
)


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text or "") if t.lower() not in _STOP]


def embed_text(text: str, dimensions: int = 512) -> list[float]:
    """Hash unigrams and bigrams into a fixed-size L2-normalised vector."""
    vec = [0.0] * dimensions
    tokens = _tokens(text)
    features: Counter[str] = Counter(tokens)
    for a, b in zip(tokens, tokens[1:], strict=False):
        features[f"{a}_{b}"] += 1
    for feature, count in features.items():
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dimensions
        sign = 1.0 if digest[4] & 1 else -1.0
        weight = 1.0 + math.log(count)
        vec[idx] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        n = min(len(a), len(b))
        a, b = a[:n], b[:n]
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    return max(-1.0, min(1.0, dot))


def dense_scores(query: str, documents: list[str], *, dimensions: int = 512) -> list[float]:
    q = embed_text(query, dimensions)
    return [cosine_similarity(q, embed_text(doc, dimensions)) for doc in documents]
