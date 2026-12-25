from __future__ import annotations

from datetime import date

import pytest

from adapters.tms_client import TMSClient, build_idempotency_key
from core.pii_redactor import PIIRedactor
from core.policy_guard import PolicyGuard
from core.state_machine import (
    CaseContext,
    ExtractedIntent,
    NDRStateMachine,
    ReasonCode,
    State,
    validate_delivery_date,
)


def test_pii_redaction_and_rehydration():
    redactor = PIIRedactor()
    raw = "Call Rahul Sharma at 9876543210, flat 402 MG Road, pincode 122001"
    result = redactor.redact(
        raw,
        known_name="Rahul Sharma",
        known_phone="9876543210",
        known_address="flat 402 MG Road",
    )

    assert "Rahul Sharma" not in result.sanitized_text
    assert "9876543210" not in result.sanitized_text
    assert "flat 402 MG Road" not in result.sanitized_text
    assert "122001" not in result.sanitized_text
    assert result.rehydrate(result.sanitized_text) == raw


@pytest.mark.parametrize(
    "msg",
    ["STOP", "stop please", "band karo", "message mat karo", "unsubscribe", "बंद करो", "நிறுத்து"],
)
def test_opt_out_interceptor_matches(msg: str):
    assert PolicyGuard.is_opt_out(msg) is True


def test_opt_out_interceptor_ignores_normal_reply():
    assert PolicyGuard.is_opt_out("Please deliver tomorrow morning") is False


@pytest.mark.parametrize(
    "draft",
    [
        "Pay online and get 10% off!",
        "We will give you a discount on prepaid.",
        "Instant cashback available today.",
        "Don't worry, refund is guaranteed.",
    ],
)
def test_policy_guard_blocks_unauthorized_promises(draft: str):
    result = PolicyGuard.validate_outgoing_message(draft)
    assert result.is_safe is False


def test_date_validation_window_and_sunday_ban():
    # Wednesday, Dec 23, 2026
    today = date(2026, 12, 23)
    assert validate_delivery_date("2026-12-23", today=today) == (True, None)
    assert validate_delivery_date("2026-12-26", today=today) == (True, None)  # +3 days (Sat)
    assert validate_delivery_date("2026-12-27", today=today) == (False, "date_out_of_window")
    assert validate_delivery_date("2026-12-22", today=today) == (False, "date_out_of_window")

    # Friday, Dec 25, 2026 -> Sunday Dec 27 is within +3 days, must be blocked
    friday = date(2026, 12, 25)
    assert validate_delivery_date("2026-12-27", today=friday) == (False, "sunday_not_allowed")


def test_state_machine_reschedule_happy_path():
    sm = NDRStateMachine()
    ctx = CaseContext(ndr_id="NDR-101", attempt_no=1, reason_code=ReasonCode.CUSTOMER_NOT_REACHABLE)
    extracted = ExtractedIntent(
        intent="reschedule",
        detected_language="hinglish",
        preferred_date="2026-12-24",
        preferred_slot="morning",
        confidence=0.92,
    )

    res = sm.process_intent(ctx, extracted, today=date(2026, 12, 23))
    assert res.new_state == State.RESCUED
    assert ctx.language == "hinglish"
    assert res.tms_action == {
        "action": "reschedule",
        "ndr_id": "NDR-101",
        "delivery_date": "2026-12-24",
        "slot": "morning",
    }


def test_state_machine_timeout_one_reminder_cap():
    sm = NDRStateMachine()
    ctx = CaseContext(ndr_id="NDR-102", attempt_no=1, reason_code=ReasonCode.FUTURE_DELIVERY_REQUESTED)

    first = sm.handle_timeout(ctx)
    assert first.new_state == State.AWAITING_INPUT
    assert ctx.reminder_sent is True

    second = sm.handle_timeout(ctx)
    assert second.new_state == State.ESCALATED


def test_idempotency_key_is_deterministic():
    p1 = {"slot": "morning", "ndr_id": "NDR-1", "delivery_date": "2026-12-24"}
    p2 = {"ndr_id": "NDR-1", "delivery_date": "2026-12-24", "slot": "morning"}
    assert build_idempotency_key("NDR-1", "reschedule", p1) == build_idempotency_key(
        "NDR-1", "reschedule", p2
    )


@pytest.mark.parametrize(
    "message",
    ["Please stop by tomorrow", "कल से मैसेज मत भेजना", "நாளை நிறுத்து"],
)
def test_opt_out_requires_immediate_request(message: str):
    assert PolicyGuard.is_opt_out(message) is False


def test_unicode_digits_are_redacted_before_llm():
    redactor = PIIRedactor()
    result = redactor.redact("मेरा फोन ९८७६५४३२१० है")
    assert "९" not in result.sanitized_text
    assert "[PHONE_" in result.sanitized_text


@pytest.mark.asyncio
async def test_tms_client_uses_sandbox_bearer_auth_and_v1_routes():
    client = TMSClient("https://sandbox.example/v1", "test-key")
    try:
        assert client.base_url == "https://sandbox.example"
        assert client._client.headers["Authorization"] == "Bearer test-key"
    finally:
        await client.close()
