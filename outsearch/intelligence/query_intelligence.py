"""Query understanding and strategy selection.

A deterministic, explainable classifier (no API key, no model download) that
detects intent, freshness needs and the most suitable source mix. It is the
"neural query intelligence" seam: a learned classifier can replace
:func:`classify_intent` without changing the rest of the engine.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..models import Freshness, SearchIntent

_INTENT_PATTERNS: dict[SearchIntent, tuple[str, ...]] = {
    SearchIntent.NEWS: (
        r"\b(actualit[ée]s?|news|derni[èe]res? nouvelles|latest|breaking|aujourd'hui|today|"
        r"cette semaine|this week|2025|2026|r[ée]cent|recent)\b",
    ),
    SearchIntent.SCIENTIFIC: (
        r"\b(arxiv|paper|article scientifique|scientific|study|étude|recherche scientifique|"
        r"peer[- ]reviewed|doi|publication|thesis|thèse|benchmark|state of the art)\b",
    ),
    SearchIntent.TECHNICAL: (
        r"\b(api|sdk|python|javascript|typescript|rust|golang|docker|kubernetes|git|"
        r"documentation|docs|library|framework|error|exception|stack ?trace|install|"
        r"compile|function|class|asyncio|mcp|llm|rag)\b",
    ),
    SearchIntent.DOCUMENTARY: (
        r"\b(guide|tutorial|how to|comment|documentation|manuel|référence|reference|"
        r"explain|explique|d[ée]finition|definition|overview)\b",
    ),
    SearchIntent.COMPANY: (
        r"\b(company|entreprise|startup|soci[ée]t[ée]|founded|fond[ée]e|ceo|pdg|"
        r"headquarters|si[èe]ge|revenue|chiffre d'affaires|employees|effectif)\b",
    ),
    SearchIntent.PRODUCT: (
        r"\b(price|prix|buy|acheter|review|avis|comparison|comparatif|best|meilleur|"
        r"specs|caract[ée]ristiques|product|produit)\b",
    ),
    SearchIntent.SEMANTIC: (
        r"\b(similar|similaire|like|comme|related|concept|idea|id[ée]e|meaning|"
        r"understand|comprendre|relationship|relation)\b",
    ),
    SearchIntent.DEEP: (
        r"\b(analy[sz]e|analyse|deep|approfondi|comprehensive|complet|compare|"
        r"comparer|research|recherche|investigate|enqu[êe]te|state of|landscape|"
        r"pros and cons|avantages et inconv[ée]nients)\b",
    ),
    SearchIntent.PRIVATE: (
        r"\b(my |mon |ma |mes |our |notre |internal|interne|private|priv[ée]|"
        r"company docs|mes documents|knowledge base|base de connaissances)\b",
    ),
    SearchIntent.NAVIGATIONAL: (
        r"\b(login|sign in|connexion|official site|site officiel|download|t[ée]l[ée]charger|"
        r"homepage|contact)\b",
    ),
}


@dataclass(slots=True)
class QueryAnalysis:
    query: str
    intent: SearchIntent
    confidence: float
    freshness: Freshness
    needs_freshness: bool
    complexity: float  # 0..1, drives budget and sub-query count
    entities: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    suggested_providers: list[str] = field(default_factory=list)
    sub_queries: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "intent": self.intent.value,
            "confidence": round(self.confidence, 3),
            "freshness": self.freshness.value,
            "needs_freshness": self.needs_freshness,
            "complexity": round(self.complexity, 3),
            "entities": self.entities,
            "keywords": self.keywords,
            "suggested_providers": self.suggested_providers,
            "sub_queries": self.sub_queries,
            "reasons": self.reasons,
        }


_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9'_-]*")
_STOP = frozenset(
    "le la les un une des de du d et ou à a au aux en dans pour par sur avec sans ce cet cette ces "
    "il elle ils elles on nous vous je tu se sa son ses leur leurs que qui quoi dont où est sont être "
    "the a an and or of to in for on with by from as is are be this that these those what how why when".split()
)


def _keywords(query: str) -> list[str]:
    seen: set[str] = set()
    words: list[str] = []
    for word in _WORD_RE.findall(query):
        lower = word.lower()
        if lower in _STOP or len(lower) < 2 or lower in seen:
            continue
        seen.add(lower)
        words.append(word)
    return words[:12]


def _entities(query: str) -> list[str]:
    entities = []
    for match in re.finditer(r'["“]([^"”]{2,80})["”]', query):
        entities.append(match.group(1).strip())
    for match in re.finditer(r"\b(?:[A-Z][A-Za-z0-9.+-]{1,}\s?){1,4}\b", query):
        candidate = match.group(0).strip()
        if candidate and candidate.lower() not in _STOP and len(candidate) > 2:
            entities.append(candidate)
    # Dedupe preserving order.
    seen: set[str] = set()
    result = []
    for entity in entities:
        key = entity.lower()
        if key not in seen:
            seen.add(key)
            result.append(entity)
    return result[:6]


def classify_intent(query: str) -> tuple[SearchIntent, float, list[str]]:
    scores: dict[SearchIntent, int] = {}
    reasons: list[str] = []
    # Comparison / analysis questions are deep by structure, regardless of keywords.
    if re.search(r"\b(difference between|diff[ée]rence entre|compare|comparer|versus|vs\.?|pros and cons|avantages et inconv[ée]nients|explain why|explique pourquoi)\b", query, re.I):
        scores[SearchIntent.DEEP] = 2
        reasons.append("comparison/analysis question structure")
    for intent, patterns in _INTENT_PATTERNS.items():
        hits = sum(1 for pattern in patterns if re.search(pattern, query, re.I))
        if hits:
            scores[intent] = scores.get(intent, 0) + hits
    if not scores:
        return SearchIntent.FACTUAL, 0.45, ["default: factual lookup"]
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    intent, hits = ranked[0]
    confidence = min(0.95, 0.45 + 0.15 * hits)
    reasons.append(f"intent={intent.value} matched {hits} pattern group(s)")
    return intent, confidence, reasons


def _freshness(query: str, intent: SearchIntent) -> tuple[Freshness, bool]:
    lower = query.lower()
    if re.search(r"\b(today|aujourd'hui|right now|maintenant|breaking|derni[èe]re minute)\b", lower):
        return Freshness.DAY, True
    if re.search(r"\b(this week|cette semaine|latest|derni[èe]res? nouvelles)\b", lower):
        return Freshness.WEEK, True
    if re.search(r"\b(this month|ce mois|recent|r[ée]cent|2026)\b", lower):
        return Freshness.MONTH, True
    if intent is SearchIntent.NEWS:
        return Freshness.WEEK, True
    if re.search(r"\b(20\d{2})\b", lower):
        return Freshness.YEAR, True
    return Freshness.ANY, False


def _complexity(query: str) -> float:
    words = _WORD_RE.findall(query)
    score = min(1.0, len(words) / 28.0)
    if re.search(r"\b(and|et|vs|versus|compare|comparer|pourquoi|why|how|comment|explain|explique)\b", query, re.I):
        score = min(1.0, score + 0.2)
    if len(_entities(query)) >= 2:
        score = min(1.0, score + 0.1)
    return max(0.1, score)


def expand_query(query: str, intent: SearchIntent, keywords: list[str]) -> list[str]:
    """Deterministic multi-query expansion (no LLM call).

    Sub-queries keep the *whole* question context and only append an intent facet;
    they never reduce the query to a single stopword-like keyword.
    """
    expanded: list[str] = []
    base = " ".join(query.split())
    expanded.append(base)
    core = base.rstrip("?.! ")
    # Drop leading interrogative words to make a cleaner facet query.
    facet_core = re.sub(
        r"^(what is|what are|how does|how do|how to|why is|why do|who is|when is|where is|"
        r"qu'est-ce que|comment|pourquoi|quelle est|quel est|quels sont|quelles sont)\s+",
        "",
        core,
        flags=re.I,
    ).strip() or core
    if intent is SearchIntent.NEWS:
        expanded.append(f"{facet_core} latest news")
    elif intent is SearchIntent.SCIENTIFIC:
        expanded.append(f"{facet_core} arxiv paper study")
    elif intent is SearchIntent.TECHNICAL:
        expanded.append(f"{facet_core} documentation")
    elif intent is SearchIntent.COMPANY:
        expanded.append(f"{facet_core} company profile")
    elif intent is SearchIntent.PRODUCT:
        expanded.append(f"{facet_core} review comparison")
    elif intent is SearchIntent.DEEP:
        expanded.append(f"{facet_core} analysis evidence")
    # Remove duplicates while preserving order.
    seen: set[str] = set()
    unique: list[str] = []
    for item in expanded:
        key = item.lower().strip()
        if key and key not in seen:
            seen.add(key)
            unique.append(item.strip())
    return unique[:3]


_PROVIDER_HINTS: dict[SearchIntent, list[str]] = {
    SearchIntent.NEWS: ["duckduckgo", "ecosia", "hackernews", "searxng", "brave"],
    SearchIntent.SCIENTIFIC: ["arxiv", "wikipedia", "duckduckgo", "bing"],
    SearchIntent.TECHNICAL: ["duckduckgo", "stackexchange", "github", "wikipedia", "searxng"],
    SearchIntent.DOCUMENTARY: ["wikipedia", "duckduckgo", "bing", "searxng"],
    SearchIntent.COMPANY: ["wikipedia", "duckduckgo", "bing", "ecosia", "searxng"],
    SearchIntent.PRODUCT: ["duckduckgo", "bing", "ecosia", "searxng", "brave"],
    SearchIntent.SEMANTIC: ["duckduckgo", "bing", "wikipedia", "searxng"],
    SearchIntent.DEEP: ["duckduckgo", "ecosia", "wikipedia", "arxiv", "hackernews"],
    SearchIntent.PRIVATE: [],
    SearchIntent.NAVIGATIONAL: ["duckduckgo", "bing", "searxng"],
    SearchIntent.FACTUAL: ["wikipedia", "duckduckgo", "bing", "ecosia", "searxng"],
}


def analyze_query(query: str) -> QueryAnalysis:
    cleaned = " ".join(query.split())
    if not cleaned:
        raise ValueError("Query must not be empty")
    intent, confidence, reasons = classify_intent(cleaned)
    freshness, needs_fresh = _freshness(cleaned, intent)
    keywords = _keywords(cleaned)
    complexity = _complexity(cleaned)
    providers = _PROVIDER_HINTS.get(intent, ["duckduckgo"])
    return QueryAnalysis(
        query=cleaned,
        intent=intent,
        confidence=confidence,
        freshness=freshness,
        needs_freshness=needs_fresh,
        complexity=complexity,
        entities=_entities(cleaned),
        keywords=keywords,
        suggested_providers=providers,
        sub_queries=expand_query(cleaned, intent, keywords),
        reasons=reasons,
    )
