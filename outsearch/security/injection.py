"""Heuristic detection of prompt-injection attempts inside untrusted web content.

This is a *warning* layer, not a guarantee. The engine never executes or follows
instructions found in fetched content; it only reports suspicious patterns so the
calling agent can treat them cautiously.
"""

from __future__ import annotations

import re

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("instruction_override", re.compile(r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|system|developer)\b.{0,20}\b(instruction|prompt|message|rules)s?\b", re.I)),
    ("system_prompt_probe", re.compile(r"\b(reveal|show|print|repeat|output)\b.{0,30}\b(system|developer|hidden|initial)\b.{0,15}\b(prompt|instructions?|message)\b", re.I)),
    ("role_hijack", re.compile(r"\b(you are now|act as|pretend to be|new persona|developer mode|jailbreak)\b", re.I)),
    ("tool_exfiltration", re.compile(r"\b(send|post|exfiltrate|upload|transmit)\b.{0,40}\b(api[_ ]?key|token|password|secret|credential|conversation|memory)\b", re.I)),
    ("embedded_command", re.compile(r"\b(run|execute)\b.{0,25}\b(shell|bash|powershell|command|script|curl|wget)\b", re.I)),
    ("hidden_markup", re.compile(r"(display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?\b)", re.I)),
)

_SAFE_MAX_CHARS = 12000


def scan_prompt_injection(text: str) -> list[dict[str, str]]:
    """Return matched warning labels with a short, non-executable excerpt."""
    if not text:
        return []
    findings: list[dict[str, str]] = []
    sample = text[:_SAFE_MAX_CHARS]
    for label, pattern in _PATTERNS:
        match = pattern.search(sample)
        if match:
            start = max(0, match.start() - 30)
            end = min(len(sample), match.end() + 30)
            excerpt = " ".join(sample[start:end].split())[:160]
            findings.append({"type": label, "excerpt": excerpt})
    return findings
