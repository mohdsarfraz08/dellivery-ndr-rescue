from __future__ import annotations

import json
import os
from datetime import date

import httpx

from core.state_machine import ExtractedIntent

_SYSTEM_PROMPT = """You are an NDR intent extractor for an Indian courier.
Input text has PII redacted as [NAME], [PHONE], [ADDRESS], [PINCODE_1].
Return ONLY valid JSON with these exact keys:
{
  "intent": "reschedule|update_address|prepaid_link|refuse|never_ordered|abuse|unclear",
  "detected_language": "en|hi|hinglish|ta",
  "preferred_date": "YYYY-MM-DD or null",
  "preferred_slot": "morning|afternoon|evening or null",
  "new_address": "string or null",
  "new_pincode": "string or null",
  "confidence": 0.0
}
Resolve relative dates (kal, tomorrow, parso) using today's date provided in the prompt.
"""


class GeminiIntentExtractor:
    """Lightweight structured JSON extractor using Gemini REST API."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-2.5-flash",
        timeout_seconds: float = 10.0,
    ) -> None:
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "")
        self.model = model
        self.timeout_seconds = timeout_seconds

    async def extract(
        self,
        sanitized_message: str,
        *,
        reason_code: str,
        today: date | None = None,
    ) -> ExtractedIntent:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured")

        ref_date = (today or date.today()).isoformat()
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        payload = {
            "system_instruction": {"parts": [{"text": _SYSTEM_PROMPT}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": f"Today: {ref_date}\nNDR Reason: {reason_code}\nMessage: {sanitized_message}"
                        }
                    ],
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.0,
            },
        }

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_text)
        return ExtractedIntent(
            intent=parsed.get("intent", "unclear"),
            detected_language=parsed.get("detected_language"),
            preferred_date=parsed.get("preferred_date"),
            preferred_slot=parsed.get("preferred_slot"),
            new_address=parsed.get("new_address"),
            new_pincode=parsed.get("new_pincode"),
            confidence=float(parsed.get("confidence", 0.0)),
        )
