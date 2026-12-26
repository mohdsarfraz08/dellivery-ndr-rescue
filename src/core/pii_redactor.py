from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# Matches Indian mobile numbers (+91, 91, or 10-digit starting with 6-9)
_PHONE_RE = re.compile(r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}\b")
# Matches 6-digit Indian pincodes
_PINCODE_RE = re.compile(r"\b[1-9]\d{5}\b")
# Matches email addresses
_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")


@dataclass
class RedactionResult:
    """Holds sanitized text safe for external LLMs plus local token mappings."""

    sanitized_text: str
    token_map: dict[str, str] = field(default_factory=dict)

    def rehydrate(self, text: str) -> str:
        """Restore original values locally (for TMS writes or Gurugram console)."""
        restored = text
        for token, original in self.token_map.items():
            restored = restored.replace(token, original)
        return restored


class PIIRedactor:
    """Strips customer PII before LLM calls and restores it locally afterward."""

    def redact(
        self,
        text: str,
        *,
        known_name: str | None = None,
        known_phone: str | None = None,
        known_address: str | None = None,
    ) -> RedactionResult:
        token_map: dict[str, str] = {}
        sanitized = unicodedata.normalize("NFKC", text)
        devanagari = str.maketrans("०१२३४५६७८९", "0123456789")
        tamil = str.maketrans("௦௧௨௩௪௫௬௭௮௯", "0123456789")
        sanitized = sanitized.translate(devanagari).translate(tamil)

        # 1. Exact known fields from the TMS record first (longest-first avoids partial hits)
        known_fields = [
            ("[ADDRESS]", known_address),
            ("[NAME]", known_name),
            ("[PHONE]", known_phone),
        ]
        for token, value in known_fields:
            if value and value.strip():
                pattern = re.compile(re.escape(value.strip()), re.IGNORECASE)
                if pattern.search(sanitized):
                    token_map[token] = value.strip()
                    sanitized = pattern.sub(token, sanitized)

        # 2. Catch any extra phone numbers, emails, or pincodes typed inside free-text replies
        sanitized = self._replace_pattern(sanitized, _EMAIL_RE, "EMAIL", token_map)
        sanitized = self._replace_pattern(sanitized, _PHONE_RE, "PHONE", token_map)
        sanitized = self._replace_pattern(sanitized, _PINCODE_RE, "PINCODE", token_map)

        return RedactionResult(sanitized_text=sanitized, token_map=token_map)

    @staticmethod
    def _replace_pattern(
        text: str,
        pattern: re.Pattern[str],
        prefix: str,
        token_map: dict[str, str],
    ) -> str:
        counter = 0

        def _sub(match: re.Match[str]) -> str:
            nonlocal counter
            original = match.group(0)
            for existing_token, existing_val in token_map.items():
                if existing_val == original:
                    return existing_token
            counter += 1
            token = f"[{prefix}_{counter}]"
            token_map[token] = original
            return token

        return pattern.sub(_sub, text)
