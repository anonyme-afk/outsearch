"""Circuit breaker for search providers.

A provider that keeps failing (anti-bot challenge, 429, timeout, empty results)
must not slow down every request. The breaker tracks a rolling window and opens
after ``failure_threshold`` consecutive failures, then applies exponential
cooldowns (30 s → 2 min → 10 min by default). While open, the router skips the
provider entirely. In ``half_open`` state a single probe is allowed; success
closes the circuit, failure re-opens it with the next (longer) cooldown.

The breaker is process-local and lock-free: it is mutated from a single asyncio
event loop, so no threading primitives are required.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

CLOSED = "closed"
OPEN = "open"
HALF_OPEN = "half_open"


@dataclass(slots=True)
class BreakerEntry:
    state: str = CLOSED
    consecutive_failures: int = 0
    opened_until: float = 0.0
    cooldown_level: int = 0
    window: deque[bool] = field(default_factory=lambda: deque(maxlen=20))
    probes_in_flight: int = 0
    last_error: str | None = None

    def success_rate(self) -> float:
        if not self.window:
            return 0.0
        return sum(1 for ok in self.window if ok) / len(self.window)


class CircuitBreaker:
    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        cooldowns: tuple[int, ...] = (30, 120, 600),
        window_size: int = 20,
    ) -> None:
        self.failure_threshold = max(1, failure_threshold)
        self.cooldowns = tuple(cooldowns) or (30, 120, 600)
        self.window_size = max(1, window_size)
        self._entries: dict[str, BreakerEntry] = {}

    def _entry(self, name: str) -> BreakerEntry:
        entry = self._entries.get(name)
        if entry is None:
            entry = BreakerEntry(window=deque(maxlen=self.window_size))
            self._entries[name] = entry
        return entry

    def allow(self, name: str) -> bool:
        """Return True if a request may be attempted now."""
        entry = self._entry(name)
        now = time.monotonic()
        if entry.state == OPEN:
            if now >= entry.opened_until:
                # Transition once to half-open; the single probe is counted below.
                entry.state = HALF_OPEN
                entry.probes_in_flight = 0
            else:
                return False
        if entry.state == HALF_OPEN:
            # Allow exactly one probe at a time.
            if entry.probes_in_flight >= 1:
                return False
            entry.probes_in_flight += 1
            return True
        return True

    def record(self, name: str, *, ok: bool, error: str | None = None) -> None:
        entry = self._entry(name)
        entry.window.append(ok)
        if ok:
            entry.consecutive_failures = 0
            entry.state = CLOSED
            entry.cooldown_level = 0
            entry.opened_until = 0.0
            entry.probes_in_flight = 0
            entry.last_error = None
            return
        entry.consecutive_failures += 1
        entry.last_error = error
        entry.probes_in_flight = 0
        should_open = entry.consecutive_failures >= self.failure_threshold or entry.state == HALF_OPEN
        if should_open:
            cooldown = self.cooldowns[min(entry.cooldown_level, len(self.cooldowns) - 1)]
            entry.state = OPEN
            entry.opened_until = time.monotonic() + cooldown
            entry.cooldown_level = min(entry.cooldown_level + 1, len(self.cooldowns) - 1)

    def state(self, name: str) -> str:
        entry = self._entries.get(name)
        if entry is None:
            return CLOSED
        if entry.state == OPEN and time.monotonic() >= entry.opened_until:
            return HALF_OPEN
        return entry.state

    def snapshot(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for name, entry in self._entries.items():
            remaining = max(0.0, entry.opened_until - time.monotonic()) if entry.state == OPEN else 0.0
            result[name] = {
                "state": self.state(name),
                "consecutive_failures": entry.consecutive_failures,
                "success_rate": round(entry.success_rate(), 3),
                "cooldown_remaining_s": round(remaining, 1),
                "last_error": entry.last_error,
            }
        return result

    def reset(self, name: str | None = None) -> None:
        if name is None:
            self._entries.clear()
        else:
            self._entries.pop(name, None)
