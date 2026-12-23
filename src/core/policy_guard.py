from __future__ import annotations

import re
from dataclasses import dataclass

# Deterministic pre-LLM opt-out phrases (case-insensitive)
_OPT_OUT_PATTERNS = [
    re.compile(r"\bstop\b", re.IGNORECASE),
    re.compile(r"\bunsubscribe\b", re.IGNORECASE),
    re.compile(r"\bopt[\s-]?out\b", re.IGNORECASE),
    re.compile(r"\bband\s*karo\b", re.IGNORECASE),
    re.compile(r"\bmessage\s*mat\s*karo\b", re.IGNORECASE),
    re.compile(r"\bmat\s*bhejo\b", re.IGNORECASE),
    re.compile(r"बंद\s*करो"),
    re.compile(r"मैसेज\s*मत\s*करो"),
    re.compile(r"நிறுத்து"),  # Tamil: stop
]

# Post-LLM output filter blocking unauthorized brand/financial promises
_BLOCKED_OUTPUT_PATTERNS = [
    re.compile(r"\b\d+\s*%\s*off\b", re.IGNORECASE),
    re.compile(r"\bdiscount\b", re.IGNORECASE),
    re.compile(r"\bcashback\b", re.IGNORECASE),
    re.compile(r"\brefund\b", re.IGNORECASE),
    re.compile(r"\bfree\s+delivery\b", re.IGNORECASE),
    re.compile(r"\bextra\s+off\b", re.IGNORECASE),
]


@dataclass
class OutputValidationResult:
    is_safe: bool
    reason: str | None = None


class PolicyGuard:
    """Deterministic pre-LLM and post-LLM compliance checks."""

    @staticmethod
    def is_opt_out(message: str) -> bool:
        """Return True if customer requested opt-out (runs before any LLM call)."""
        text = message.strip()
        if not text:
            return False
        return any(pattern.search(text) for pattern in _OPT_OUT_PATTERNS)

    @staticmethod
    def validate_outgoing_message(text: str) -> OutputValidationResult:
        """Block unauthorized discounts, cashback, refunds, or free delivery claims."""
        for pattern in _BLOCKED_OUTPUT_PATTERNS:
            if pattern.search(text):
                return OutputValidationResult(
                    is_safe=False,
                    reason=f"Blocked unauthorized promise matching: {pattern.pattern}",
                )
        return OutputValidationResult(is_safe=True)
