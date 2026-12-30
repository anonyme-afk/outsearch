"""Adaptive Search Router.

Chooses which providers to query, with what budget, using observable signals:
intent, freshness, provider strengths, availability, historical latency and
observed reliability (EWMA success rate) plus cost. It never queries every
source blindly: the plan is a small, explainable subset.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..config import Config
from ..providers.base import BaseProvider
from .circuit import CircuitBreaker


@dataclass(slots=True)
class ProviderStats:
    calls: int = 0
    failures: int = 0
    total_latency_ms: float = 0.0
    last_latency_ms: float = 0.0
    reliability: float = 0.75  # EWMA prior

    def record(self, *, ok: bool, latency_ms: float) -> None:
        self.calls += 1
        if not ok:
            self.failures += 1
        self.last_latency_ms = latency_ms
        self.total_latency_ms += latency_ms
        observed = 1.0 if ok else 0.0
        alpha = 0.3 if self.calls > 1 else 1.0
        self.reliability = (1 - alpha) * self.reliability + alpha * observed

    @property
    def avg_latency_ms(self) -> float:
        return self.total_latency_ms / self.calls if self.calls else 800.0


@dataclass(slots=True)
class RoutePlan:
    query: str
    providers: list[str]
    per_provider_limit: int
    total_timeout_s: float
    use_expansion: bool
    reasons: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)


class AdaptiveSearchRouter:
    def __init__(
        self,
        config: Config,
        providers: dict[str, BaseProvider],
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self.config = config
        self.providers = providers
        self.stats: dict[str, ProviderStats] = {name: ProviderStats() for name in providers}
        self.breaker = breaker or CircuitBreaker(
            failure_threshold=config.search.breaker_failures,
            cooldowns=config.search.breaker_cooldowns,
        )

    def plan(
        self,
        *,
        query: str,
        intent: str,
        freshness: str,
        suggested: list[str],
        requested_providers: list[str] | None = None,
        limit: int = 10,
        total_timeout_s: float | None = None,
    ) -> RoutePlan:
        reasons: list[str] = []
        available = {
            name: p
            for name, p in self.providers.items()
            if p.available and self.breaker.allow(name)
        }
        skipped_open = [name for name, p in self.providers.items() if p.available and not self.breaker.allow(name)]
        if not available:
            # Degraded mode: if every circuit is open (mass anti-bot event), retry the
            # free providers anyway rather than returning zero results for every query.
            degraded = [name for name, p in self.providers.items() if p.available and p.cost == 0]
            if degraded:
                available = {name: self.providers[name] for name in degraded}
                reasons.append("all circuits open: degraded retry of free providers")
            else:
                return RoutePlan(query, [], 0, 0.0, False, ["no provider available"])

        if requested_providers:
            chosen = [name for name in requested_providers if name in available]
            reasons.append(f"explicit provider selection: {chosen or 'none available'}")
            return RoutePlan(
                query=query,
                providers=chosen,
                per_provider_limit=min(limit, self.config.search.max_limit),
                total_timeout_s=total_timeout_s or self.config.search.total_timeout_s,
                use_expansion=False,
                reasons=reasons,
            )

        scores: dict[str, float] = {}
        for name, provider in available.items():
            stat = self.stats.get(name, ProviderStats())
            strength_bonus = 0.30 if intent in provider.strengths or "general" in provider.strengths else 0.0
            freshness_bonus = 0.10 if freshness in {"day", "week", "month"} and "news" in provider.strengths else 0.0
            suggestion_bonus = 0.20 if name in suggested else 0.0
            latency_penalty = min(0.20, stat.avg_latency_ms / 30000.0)
            reliability_bonus = 0.25 * stat.reliability
            cost_penalty = 0.35 * provider.cost
            score = 0.15 + strength_bonus + freshness_bonus + suggestion_bonus + reliability_bonus - latency_penalty - cost_penalty
            scores[name] = round(score, 4)

        ordered = sorted(scores, key=lambda name: scores[name], reverse=True)
        # Budget: enough free providers to survive one or two anti-bot challenges.
        # Paid providers are only added when they are explicitly requested or
        # clearly rank above the free pool for deep/scientific/news intents.
        if intent in {"deep", "scientific", "news", "semantic"}:
            max_providers = 4
        elif intent in {"technical", "documentary", "company", "product"}:
            max_providers = 3
        else:
            max_providers = 3
        # Prefer free providers first (cost 0); commercial ones only fill remaining slots
        # if they score higher than the worst selected free provider.
        chosen: list[str] = []
        for name in ordered:
            provider = available[name]
            if len(chosen) < max_providers:
                if provider.cost == 0 or len(chosen) < max(1, max_providers - 1):
                    chosen.append(name)
                elif scores[name] > 0.6:
                    chosen.append(name)
        if not chosen:
            chosen = ordered[:1]
        # If a previously reliable provider just failed, include the next healthy one
        # so a single challenge does not leave the query with zero results.
        if len(chosen) < max_providers:
            for name in ordered:
                if name not in chosen:
                    chosen.append(name)
                if len(chosen) >= max_providers:
                    break
        # Degraded probe: never run a single-provider plan when free alternatives exist.
        # If anti-bot cooldowns left fewer than 2 healthy providers, add open-circuit free
        # providers as probes (bounded by the circuit's half-open logic at call time).
        if len(chosen) < 2:
            for name in ordered:
                if name not in chosen and len(chosen) < 2:
                    chosen.append(name)
            if len(chosen) < 2:
                for name, provider in self.providers.items():
                    if name in chosen or not provider.available or provider.cost > 0:
                        continue
                    chosen.append(name)
                    if len(chosen) >= 2:
                        break
                reasons.append("degraded probe: added free provider(s) to avoid a single-source plan")
        reasons.append(f"intent={intent}; selected {chosen} from {len(available)} available provider(s)")
        if skipped_open:
            reasons.append(f"circuit open, skipped: {sorted(set(skipped_open))}")
        per_provider = max(3, min(limit, self.config.search.max_limit))
        return RoutePlan(
            query=query,
            providers=chosen,
            per_provider_limit=per_provider,
            total_timeout_s=total_timeout_s or self.config.search.total_timeout_s,
            use_expansion=intent in {"deep", "scientific", "technical", "news"},
            reasons=reasons,
            scores=scores,
        )

    def record(
        self,
        provider: str,
        *,
        ok: bool,
        latency_ms: float,
        error: str | None = None,
        count_for_breaker: bool = True,
    ) -> None:
        self.stats.setdefault(provider, ProviderStats()).record(ok=ok, latency_ms=latency_ms)
        if count_for_breaker:
            self.breaker.record(provider, ok=ok, error=error)

    def snapshot(self) -> dict[str, Any]:
        return {
            name: {
                "circuit": self.breaker.state(name),
                "calls": s.calls,
                "failures": s.failures,
                "reliability": round(s.reliability, 3),
                "avg_latency_ms": round(s.avg_latency_ms, 1),
            }
            for name, s in self.stats.items()
        }
