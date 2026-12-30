"""Pure-Python BM25 implementation (no external dependency)."""

from __future__ import annotations

import math
import re
from collections import Counter

_TOKEN_RE = re.compile(r"[a-z0-9à-öø-ÿ]+(?:'[a-zà-öø-ÿ]+)?", re.I)
_STOPWORDS = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the to was were will with this these those".split()
)


def tokenize(text: str) -> list[str]:
    tokens = [t.lower() for t in _TOKEN_RE.findall(text or "")]
    return [t for t in tokens if t not in _STOPWORDS and len(t) > 1]


def bm25_scores(
    query: str,
    documents: list[str],
    *,
    k1: float = 1.2,
    b: float = 0.75,
) -> list[float]:
    """Return BM25 scores for each document (higher is better)."""
    query_terms = tokenize(query)
    if not documents:
        return []
    if not query_terms:
        return [0.0 for _ in documents]
    tokenized = [tokenize(doc) for doc in documents]
    doc_freq: Counter[str] = Counter()
    for tokens in tokenized:
        for term in set(tokens):
            doc_freq[term] += 1
    n_docs = len(documents)
    avgdl = sum(len(t) for t in tokenized) / max(1, n_docs)
    scores: list[float] = []
    for tokens in tokenized:
        tf = Counter(tokens)
        dl = len(tokens)
        score = 0.0
        for term in query_terms:
            freq = tf.get(term, 0)
            if freq == 0:
                continue
            df = doc_freq.get(term, 0)
            idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
            denom = freq + k1 * (1.0 - b + b * dl / max(1e-9, avgdl))
            score += idf * (freq * (k1 + 1.0)) / max(1e-9, denom)
        scores.append(score)
    return scores
