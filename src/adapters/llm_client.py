from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone

import httpx

from core.state_machine import ExtractedIntent

_SYSTEM_PROMPT = """You are an NDR intent extractor for an Indian courier.
Input text has PII redacted as [NAME], [PHONE], [ADDRESS], [PINCODE_1].
Return ONLY valid JSON with these exact keys:
{
  "intent": "reschedule|update_address|prepaid_link|refuse|never_ordered|accept_delivery|confirm|deny|abuse|unclear",
  "detected_language": "en|hi|hinglish|ta",
  "preferred_date": "YYYY-MM-DD or null",
  "preferred_slot": "morning|afternoon|evening or null",
  "new_address": "string or null",
  "new_landmark": "string or null",
  "new_city": "string or null",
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
            new_landmark=parsed.get("new_landmark"),
            new_city=parsed.get("new_city"),
            new_pincode=parsed.get("new_pincode"),
            confidence=float(parsed.get("confidence", 0.0)),
        )


def parse_address(message: str) -> dict[str, str] | None:
    text = unicodedata.normalize("NFKC", message)
    pincode_match = re.search(
        r"\b(?:pin(?:code)?|पिन(?:कोड)?|பின்கோடு)\s*[:\-]?\s*([1-9]\d{4,6})\b",
        text,
        re.IGNORECASE,
    )
    if not pincode_match:
        pincode_match = re.search(r"\b([1-9]\d{5})\b", text)
    if not pincode_match:
        pincode_match = re.search(r"\b([1-9]\d{4})\b", text)
    address_marker = re.search(
        r"\b(?:flat|house|ghar|address|road|sector|cross|nagar|apartment)\b",
        text,
        re.IGNORECASE,
    )
    if pincode_match and not address_marker:
        return {
            "line1": "",
            "landmark": "",
            "pincode": pincode_match.group(1),
        }
    if not pincode_match:
        return None

    landmark_match = re.search(
        r"\b(?:near|landmark)\s+([^,\n]+)",
        text,
        re.IGNORECASE,
    )
    if not landmark_match:
        landmark_match = re.search(
            r"([^,\n]+?)\s+(?:ke\s+paas|के\s+पास|அருகில்)",
            text,
            re.IGNORECASE,
        )
    landmark = landmark_match.group(1).strip() if landmark_match else ""
    landmark = re.sub(r"^(?:landmark|near)\s+", "", landmark, flags=re.IGNORECASE).strip()

    cleaned = re.sub(
        r"^(?:The address is wrong\.?\s*It is\s*|Address galat hai\.?\s*|"
        r"Ghar ka number missing tha\.?\s*|House no is missing\.?\s*Full address:\s*|"
        r"पता गलत है[।.]?\s*|முகவரி தவறு\.?\s*|Address\s+)",
        "",
        text,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r",?\s*(?:near|landmark)\s+[^,]+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r",?\s*[^,]+\s+(?:ke\s+paas|के\s+पास|அருகில்)",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r",?\s*(?:pin(?:code)?|पिन(?:कोड)?|பின்கோடு)\s*[:\-]?\s*[1-9]\d{4,6}",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r",?\s+[1-9]\d{4,6}\b", "", cleaned)
    line1 = re.sub(r"\s+", " ", cleaned).strip(" ,.")

    return {
        "line1": line1,
        "landmark": landmark,
        "pincode": pincode_match.group(1),
    }


def extract_rule_based(
    message: str,
    today: date | None = None,
    use_address_parser: bool = True,
) -> ExtractedIntent:
    text = message.lower()
    intent = "unclear"
    if re.search(r"^\s*(?:no|नहीं|வேண்டாம்)\s*[.!]?$", text, re.IGNORECASE):
        intent = "deny"
    elif re.search(
        r"(?:don't|do\s*not|मत|नहीं).*?(?:deliver|delivery|भेज|चाहिए)",
        text,
        re.IGNORECASE,
    ) or re.search(r"\b(?:i\s+)?don't\s+want\b.*\b(?:this\s+)?parcel\b", text, re.IGNORECASE):
        intent = "refuse"
    elif re.search(r"\b(?:please\s+)?return\b.*\b(?:parcel|shipment|package|item)\b", text, re.IGNORECASE) or re.search(
        r"(?:never|not|नहीं|வேண்டாம்).*?(?:want|order|ordered|चाहिए|வாங்க)",
        text,
        re.IGNORECASE,
    ):
        intent = "never_ordered"
    elif re.search(
        r"(?:\byes\b|\bhaan\b|\bha\b|\bhaanji\b|\bsahi\b|\bcorrect\b|हाँ|हां|ஆம்|சரி)",
        text,
        re.IGNORECASE,
    ) and len(text.split()) <= 12:
        intent = "confirm"
    elif re.search(r"\b(refund|discount|cashback)\b", text):
        intent = "unclear"
    elif re.search(r"\babuse|fight|idiot|stupid\b", text):
        intent = "abuse"
    elif re.search(
        r"(?:never ordered|cancel parcel|don't want|नहीं चाहिए|வாங்க விரும்ப)",
        text,
        re.IGNORECASE,
    ):
        intent = "never_ordered"
    elif re.search(r"\b(?:want|wants|still want|deliver|delivery)\b.*\b(?:deliver|delivery|yes|want)\b", text):
        intent = "accept_delivery"
    elif re.search(r"(?:\baddress\b|\bhouse\b|\bflat\b|\blandmark\b|\bpincode\b|पता|मुकावर|முகவரி)", text, re.IGNORECASE):
        intent = "update_address"
    elif re.search(
        r"(?:\bprepaid\b|\bpay now\b|\bpayment link\b|ऑनलाइन|पैसे|பணம்|ஆன்லைன்)",
        text,
        re.IGNORECASE,
    ):
        intent = "prepaid_link"
    elif re.search(
        r"(?:\bdeliver\b|\bdelivery\b|\breschedule\b|\btomorrow\b|\btoday\b|"
        r"\bmorning\b|\bafternoon\b|\bevening\b|\bkal\b|\bparso\b|"
        r"\bsubah\b|\bshaam\b|\bdopahar\b|कल|परसों|सुबह|शाम|दोपहर|tomorrow)",
        text,
        re.IGNORECASE,
    ):
        intent = "reschedule"

    date_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    preferred_date = date_match.group(1) if date_match else None
    if preferred_date is None:
        today_ist = today or datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
        if re.search(r"\b(?:day after tomorrow|parso|परसों)\b", text):
            preferred_date = (today_ist + timedelta(days=2)).isoformat()
        elif re.search(r"\btomorrow\b|कल\b", text):
            preferred_date = (today_ist + timedelta(days=1)).isoformat()
        elif re.search(r"\btoday\b|आज\b", text):
            preferred_date = today_ist.isoformat()
    slot_match = next((slot for slot in ("morning", "afternoon", "evening") if slot in text), None)
    if slot_match is None:
        if re.search(r"subah|सुबह|morning", text):
            slot_match = "morning"
        elif re.search(r"shaam|शाम|evening", text):
            slot_match = "evening"
        elif re.search(r"dopahar|दोपहर|afternoon", text):
            slot_match = "afternoon"
    address = parse_address(message) if use_address_parser else None
    pincode_match = re.search(r"\b([1-9]\d{4,6})\b", text)
    return ExtractedIntent(
        intent=intent,
        detected_language="ta" if re.search(r"[அ-ஹ]", message) else "hi" if re.search(r"[ऀ-ॿ]", message) else "en",
        preferred_date=preferred_date,
        preferred_slot=slot_match,
        new_address=address["line1"] if address else None,
        new_landmark=address["landmark"] if address else None,
        new_pincode=address["pincode"] if address else pincode_match.group(1) if pincode_match else None,
        confidence=0.8 if intent != "unclear" else 0.5,
    )
