from datetime import date

from adapters.llm_client import extract_rule_based
from api.replies import language_of, localize

PENDING = {"delivery_date": "2026-12-29", "slot": "evening"}


def test_reply_language_and_short_answers():
    assert language_of("कल शाम को भेजो", []) == "hi"
    assert language_of("yes", ["kal shaam ko bhejo"]) == "hinglish"
    assert "29-12-2026" in localize("confirm_reschedule", PENDING, "ta")


def test_words_we_ask_for_are_understood():
    for word, intent in [("haan", "confirm"), ("हाँ", "confirm"), ("ஆம்", "confirm"),
                         ("nahi", "deny"), ("नहीं", "deny"), ("இல்லை", "deny")]:
        assert extract_rule_based(word, today=date(2026, 12, 28)).intent == intent, word
