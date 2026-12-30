"""Recursive Research Engine.

Pipeline: decompose the question into sub-queries -> run parallel searches ->
extract top sources -> detect gaps -> targeted follow-up queries -> compare
sources -> produce a sourced synthesis. Strict time, depth and source budgets.
The synthesis is extractive (quotes + provenance), never invented prose.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from ..models import ResearchReport, SearchIntent, SearchResult
from ..verification.sources import SourceVerifier
from .query_intelligence import analyze_query


def _keywords_from(question: str) -> list[str]:
    return analyze_query(question).keywords


def decompose_question(question: str, *, max_subqueries: int = 5) -> list[str]:
    """Generate sub-queries from the question without an LLM call.

    Every sub-query preserves the full subject of the question and adds one
    facet, so a query about "RAG vs fine-tuning" never degrades into a search
    for the single word "difference".
    """
    analysis = analyze_query(question)
    base = " ".join(question.split())
    core = re.sub(
        r"^(what is|what are|how does|how do|how to|why is|why do|who is|when is|where is|"
        r"qu'est-ce que|comment|pourquoi|quelle est|quel est|quels sont|quelles sont)\s+",
        "",
        base.rstrip("?.! "),
        flags=re.I,
    ).strip() or base
    sub: list[str] = [base]
    intent = analysis.intent
    facet_templates: dict[SearchIntent, list[str]] = {
        SearchIntent.DEEP: ["{core} overview", "{core} comparison", "{core} evidence data", "{core} limitations risks"],
        SearchIntent.SCIENTIFIC: ["{core} arxiv paper", "{core} study results", "{core} benchmark comparison"],
        SearchIntent.NEWS: ["{core} latest news", "{core} analysis", "{core} official statement"],
        SearchIntent.TECHNICAL: ["{core} documentation", "{core} implementation example", "{core} limitations"],
        SearchIntent.COMPANY: ["{core} company profile", "{core} funding revenue", "{core} competitors"],
        SearchIntent.PRODUCT: ["{core} review", "{core} comparison", "{core} pricing specs"],
        SearchIntent.FACTUAL: ["{core} facts", "{core} official source"],
    }
    templates = facet_templates.get(intent, ["{core} explanation", "{core} evidence"])
    for template in templates:
        candidate = template.format(core=core).strip()
        if candidate and candidate.lower() not in {s.lower() for s in sub}:
            sub.append(candidate)
    # Comparison questions: split entities around "vs" / "versus" / "compare"
    # and build one sub-query per entity *plus the shared topic*.
    if re.search(r"\b(vs\.?|versus|compare|comparer|comparaison)\b", question, re.I):
        parts = re.split(r"\b(?:vs\.?|versus|compare|comparer|comparaison)\b", question, flags=re.I)
        entities = [p.strip(" ?.,") for p in parts if p.strip(" ?.,")]
        if len(entities) >= 2:
            shared_tail = ""
            # Keep trailing context (e.g. "for LLMs") on each entity query.
            tail_match = re.search(r"\bfor\s+([A-Za-z0-9 .+-]{2,30})$", core)
            if tail_match:
                shared_tail = "for " + tail_match.group(1).strip()
            for entity in entities[:3]:
                candidate = f"{entity} {shared_tail}".strip()
                if candidate.lower() not in {s.lower() for s in sub}:
                    sub.append(candidate)
    return sub[: max(1, max_subqueries)]


def _gap_queries(question: str, results: list[SearchResult], existing: set[str], *, max_new: int = 3) -> list[str]:
    """Identify missing facets and propose targeted follow-up queries."""
    text = " ".join(f"{r.title} {r.snippet} {r.content[:800]}" for r in results).lower()
    keywords = [k for k in _keywords_from(question) if len(k) > 3]
    missing = [k for k in keywords if k.lower() not in text]
    if not missing:
        missing = keywords[:2]
    proposals: list[str] = []
    base = " ".join(question.split())
    for term in missing[:max_new]:
        candidate = f"{base} {term}"[:300]
        if candidate.lower() not in existing:
            proposals.append(candidate)
            existing.add(candidate.lower())
    return proposals


class ResearchEngine:
    def __init__(self, search_engine: Any, verifier: SourceVerifier | None = None) -> None:
        self.search = search_engine
        self.verifier = verifier or SourceVerifier()

    async def research(
        self,
        question: str,
        *,
        max_subqueries: int = 5,
        max_sources: int = 8,
        time_budget_s: float = 60.0,
        max_depth: int = 2,
        cancel_event: asyncio.Event | None = None,
    ) -> ResearchReport:
        started = time.perf_counter()
        deadline = started + time_budget_s
        sub_queries = decompose_question(question, max_subqueries=max_subqueries)
        all_results: list[SearchResult] = []
        gaps: list[str] = []
        limitations: list[str] = [
            "Synthesis is extractive: it quotes and cites retrieved passages; it does not infer unstated facts.",
            "Source quality and freshness scores are transparent heuristics, not calibrated probabilities.",
        ]
        used_queries: list[str] = []
        errors: list[dict[str, str]] = []

        # Round 1: parallel sub-queries.
        round_queries = sub_queries[: max(1, max_subqueries)]
        outcomes = await asyncio.gather(
            *(
                self.search.search(
                    subq,
                    limit=min(10, max_sources),
                    include_content=True,
                    expand=False,
                    cancel_event=cancel_event,
                )
                for subq in round_queries
            ),
            return_exceptions=True,
        )
        for subq, outcome in zip(round_queries, outcomes, strict=True):
            used_queries.append(subq)
            if isinstance(outcome, Exception):
                errors.append({"query": subq, "error": str(outcome)[:200]})
                continue
            all_results.extend(outcome.results)
            errors.extend(outcome.errors)

        # Round 2: gap-driven follow-ups, bounded by time and depth.
        if max_depth >= 2 and time.perf_counter() < deadline - 5:
            existing = {q.lower() for q in used_queries}
            follow_ups = _gap_queries(question, all_results, existing, max_new=min(3, max_subqueries))
            if follow_ups:
                remaining = max(1.0, deadline - time.perf_counter())
                follow_outcomes = await asyncio.gather(
                    *(
                        self.search.search(
                            subq,
                            limit=min(8, max_sources),
                            include_content=True,
                            expand=False,
                            cancel_event=cancel_event,
                        )
                        for subq in follow_ups[:3]
                    ),
                    return_exceptions=True,
                )
                for subq, outcome in zip(follow_ups[:3], follow_outcomes, strict=True):
                    used_queries.append(subq)
                    if isinstance(outcome, Exception):
                        errors.append({"query": subq, "error": str(outcome)[:200]})
                        continue
                    all_results.extend(outcome.results)
                gaps.append(f"Targeted follow-up queries executed: {follow_ups[:3]}")

        # Rank + dedup across all rounds.
        ranked, rank_stats = self.search.ranker.rank(question, all_results, deduplicate=True, diversity=True)
        top_sources = ranked[:max_sources]

        # Verification.
        verification = self.verifier.verify(question, top_sources)

        # Build findings (extractive, one per independent source cluster).
        findings: list[dict[str, Any]] = []
        for source in verification.sources[:max_sources]:
            findings.append(
                {
                    "source_id": source["source_id"],
                    "url": source["url"],
                    "domain": source["domain"],
                    "title": source["title"],
                    "published": source["published"],
                    "excerpt": source["excerpt"],
                    "status": source["status"],
                }
            )

        # Simple extractive synthesis grouped by corroboration.
        lines: list[str] = [f"## Synthèse sourcée — {question}", ""]
        lines.append(
            f"**{verification.independent_source_count} source(s) indépendante(s)** identifiée(s) "
            f"à partir de {rank_stats.get('input_count', 0)} résultat(s) brut(s), "
            f"après déduplication ({rank_stats.get('duplicates_removed', 0)} doublon(s) retiré(s))."
        )
        lines.append("")
        lines.append("### Éléments corroborés")
        if verification.corroborated:
            for item in verification.corroborated[:8]:
                lines.append(
                    f"- **{item['topic']}** — soutenu par {item['independent_source_count']} sources indépendantes "
                    f"({', '.join(item['supporting_sources'])})."
                )
        else:
            lines.append("- Aucun élément n'atteint le seuil de corroboration multi-sources indépendantes.")
        lines.append("")
        lines.append("### Faits / extraits par source")
        for finding in findings:
            date = f" · publié {finding['published']}" if finding["published"] else ""
            lines.append(
                f"- **[{finding['source_id']}] {finding['title']}** — {finding['domain']}{date}\n"
                f"  > {finding['excerpt']}\n"
                f"  Source: {finding['url']}"
            )
        if verification.contradictions:
            lines.append("")
            lines.append("### Contradictions potentielles à vérifier")
            for contradiction in verification.contradictions[:6]:
                lines.append(
                    f"- {contradiction['source_a']} vs {contradiction['source_b']} : {contradiction['reason']} "
                    f"(termes communs : {', '.join(contradiction['shared_terms'])})."
                )
        if gaps:
            lines.append("")
            lines.append("### Lacunes / relances")
            for gap in gaps:
                lines.append(f"- {gap}")
        if verification.unverified:
            lines.append("")
            lines.append("### Informations non vérifiées (source unique)")
            for item in verification.unverified[:8]:
                lines.append(f"- **{item['topic']}** — une seule source indépendante ({', '.join(item['supporting_sources'])}).")
        lines.append("")
        lines.append("### Limites")
        for limitation in limitations:
            lines.append(f"- {limitation}")

        stats = {
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            "sub_queries_executed": len(used_queries),
            "raw_results": len(all_results),
            "independent_sources": verification.independent_source_count,
            "rank_stats": rank_stats,
            "errors": errors[:10],
            "time_budget_s": time_budget_s,
            "within_budget": time.perf_counter() <= deadline + 0.5,
        }
        return ResearchReport(
            question=question,
            sub_queries=used_queries,
            findings=findings,
            sources=verification.sources,
            contradictions=verification.contradictions,
            gaps=gaps,
            synthesis="\n".join(lines),
            stats=stats,
            limitations=limitations,
        )
