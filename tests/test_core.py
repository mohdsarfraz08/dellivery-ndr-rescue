from __future__ import annotations

import gc
import os
import tempfile
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from adapters.llm_client import extract_rule_based, parse_address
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
from db.storage import Storage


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
    assert res.new_state == State.AWAITING_CONFIRM
    assert ctx.language == "hinglish"
    assert ctx.pending_action == {
        "action": "reschedule",
        "ndr_id": "NDR-101",
        "attempt_no": 1,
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


def test_rule_fallback_reads_tomorrow_and_full_address():
    tomorrow = extract_rule_based("Deliver tomorrow in the evening")
    assert tomorrow.intent == "reschedule"
    assert tomorrow.preferred_slot == "evening"
    assert tomorrow.preferred_date is not None

    address = extract_rule_based(
        "Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038"
    )
    assert address.intent == "update_address"
    assert address.new_address
    assert address.new_landmark
    assert address.new_pincode == "560038"


def test_duplicate_message_enqueues_only_one_reschedule():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        storage = Storage(db_path)
        payload = {
            "action": "reschedule",
            "ndr_id": "NDR-1",
            "attempt_no": 1,
            "delivery_date": "2026-12-26",
            "slot": "morning",
        }
        first = storage.enqueue_job("NDR-1", "reschedule", payload)
        duplicate = storage.enqueue_job("NDR-1", "reschedule", payload)
        assert first == duplicate
        assert len(storage.fetch_due_jobs(limit=20)) == 1
    finally:
        gc.collect()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.unlink(db_path + suffix)
            except FileNotFoundError:
                pass


@pytest.mark.asyncio
async def test_lost_tms_response_retries_with_same_idempotency_key():
    requests: list[dict[str, str]] = []

    async def handler(request):
        requests.append(dict(request.headers))
        if len(requests) == 1:
            return httpx.Response(500, request=request)
        return httpx.Response(200, json={"status": "ok"}, request=request)

    transport = httpx.MockTransport(handler)
    client = TMSClient("https://sandbox.example", "test-key", max_retries=2)
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url=client.base_url,
        transport=transport,
        headers={"Authorization": "Bearer test-key", "Content-Type": "application/json"},
    )
    try:
        await client.reschedule("DLV1", "2026-12-26", "morning")
        assert len(requests) == 2
        assert requests[0]["idempotency-key"] == requests[1]["idempotency-key"]
    finally:
        await client.close()


def test_eval_endpoint_shapes(monkeypatch):
    monkeypatch.setenv("EVAL_ENDPOINTS_ENABLED", "true")

    async def fake_fetch_ndr_by_awb(self, awb):
        return {
            "ndr_id": "NDR-EVAL-1",
            "awb": awb,
            "attempt_no": 1,
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "customer": {"name": "Test Customer", "phone": "9876543210"},
            "address": {"line1": "Test address"},
        }

    async def fake_close(self):
        return None

    monkeypatch.setattr(TMSClient, "fetch_ndr_by_awb", fake_fetch_ndr_by_awb)
    monkeypatch.setattr(TMSClient, "close", fake_close)

    from api.main import app

    with TestClient(app) as client:
        created = client.post(
            "/api/eval/conversations",
            json={"awb": "DLV-EVAL-1", "tms_api_key": "test-key"},
        )
        assert created.status_code == 200
        body = created.json()
        assert set(body) == {"conversation_id", "messages"}
        assert set(body["messages"][0]) == {"text"}

        sent = client.post(
            f"/api/eval/conversations/{body['conversation_id']}/messages",
            json={"text": "Please help"},
        )
        assert sent.status_code == 200
        assert set(sent.json()) == {"messages"}


@pytest.mark.parametrize(
    "message",
    [
        "STOP",
        "stop bhejna band karo",
        "band karo",
        "unsubscribe",
        "message mat bhejo",
    ],
)
def test_stop_samples_are_immediate_opt_out(message: str):
    assert PolicyGuard.is_opt_out(message) is True


@pytest.mark.parametrize(
    "message",
    ["please stop by tomorrow", "कल से बंद कर देना", "tomorrow please stop"],
)
def test_stop_scheduling_phrase_is_not_opt_out(message: str):
    assert PolicyGuard.is_opt_out(message) is False


def test_reschedule_requires_confirmation_before_action():
    sm = NDRStateMachine()
    ctx = CaseContext(ndr_id="NDR-1", attempt_no=1, reason_code=ReasonCode.CUSTOMER_NOT_REACHABLE)
    extracted = ExtractedIntent(
        intent="reschedule",
        preferred_date="2026-12-26",
        preferred_slot="morning",
        confidence=0.95,
    )
    res = sm.process_intent(ctx, extracted, today=date(2026, 12, 24))
    assert res.new_state == State.AWAITING_CONFIRM
    assert res.tms_action is None
    assert ctx.pending_action["action"] == "reschedule"


def test_confirm_runs_pending_reschedule_once_per_attempt():
    sm = NDRStateMachine()
    ctx = CaseContext(ndr_id="NDR-1", attempt_no=1, reason_code=ReasonCode.CUSTOMER_NOT_REACHABLE)
    ctx.state = State.AWAITING_CONFIRM
    ctx.pending_action = {
        "action": "reschedule",
        "ndr_id": "NDR-1",
        "attempt_no": 1,
        "delivery_date": "2026-12-26",
        "slot": "morning",
    }
    res = sm.process_intent(ctx, ExtractedIntent(intent="confirm", confidence=0.95))
    assert res.new_state == State.WRITE_PENDING
    assert res.tms_action["action"] == "reschedule"


def test_second_delivery_attempt_is_a_new_reschedule_pair():
    sm = NDRStateMachine()
    ctx = CaseContext(ndr_id="NDR-1", attempt_no=2, reason_code=ReasonCode.CUSTOMER_NOT_REACHABLE)
    extracted = ExtractedIntent(
        intent="reschedule",
        preferred_date="2026-12-26",
        preferred_slot="evening",
        confidence=0.95,
    )
    res = sm.process_intent(ctx, extracted, today=date(2026, 12, 24))
    assert res.new_state == State.AWAITING_CONFIRM
    assert ctx.pending_action["attempt_no"] == 2


def test_rejected_pincode_keeps_address_flow_open():
    sm = NDRStateMachine()
    ctx = CaseContext(ndr_id="NDR-2", attempt_no=1, reason_code=ReasonCode.ADDRESS_ISSUE)
    extracted = ExtractedIntent(
        intent="update_address",
        new_address="Flat 302",
        new_landmark="SBI ATM",
        new_pincode="560038",
        confidence=0.95,
    )
    res = sm.process_intent(ctx, extracted, pincode_serviceable=False)
    assert res.new_state == State.AWAITING_INPUT
    assert res.reply_key == "escalate_unserviceable_pincode" or res.reply_key == "ask_address_details"


@pytest.mark.parametrize(
    ("message", "offset"),
    [
        ("Please deliver parso evening", 2),
        ("Deliver day after tomorrow morning", 2),
        ("कल शाम को भेज दीजिए", 1),
        ("Tomorrow afternoon please", 1),
    ],
)
def test_relative_delivery_dates(message: str, offset: int):
    base = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    parsed = extract_rule_based(message)
    assert parsed.preferred_date == (base + timedelta(days=offset)).isoformat()


@pytest.mark.parametrize(
    ("message", "line1", "landmark", "pincode"),
    [
        (
            "The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038",
            "Flat 302, Shanti Apartments, Sector 21",
            "SBI ATM",
            "560038",
        ),
        (
            "Address galat hai. Flat 302, Shanti Apartments, Sector 21, Reliance Fresh ke paas, pincode 226010",
            "Flat 302, Shanti Apartments, Sector 21",
            "Reliance Fresh",
            "226010",
        ),
        (
            "Ghar ka number missing tha. House 14, 2nd Cross, Kamaraj Nagar, landmark Hanuman temple, pin 411021",
            "House 14, 2nd Cross, Kamaraj Nagar",
            "Hanuman temple",
            "411021",
        ),
    ],
)
def test_address_parser_returns_tms_fields(message: str, line1: str, landmark: str, pincode: str):
    parsed = parse_address(message)
    assert parsed is not None
    assert parsed["line1"] == line1
    assert parsed["landmark"] == landmark
    assert parsed["pincode"] == pincode


def test_reschedule_slot_is_reserved_before_write():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        storage = Storage(db_path)
        assert storage.reserve_reschedule_slot("NDR-1", 1)
        assert not storage.reserve_reschedule_slot("NDR-1", 1)
        assert storage.reserve_reschedule_slot("NDR-1", 2)
    finally:
        gc.collect()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.unlink(db_path + suffix)
            except FileNotFoundError:
                pass


def test_relative_dates_use_repeatable_monday():
    monday = date(2026, 12, 28)
    assert extract_rule_based("deliver tomorrow evening", today=monday).preferred_date == "2026-12-29"
    assert extract_rule_based("day after tomorrow morning", today=monday).preferred_date == "2026-12-30"
    assert extract_rule_based("parso shaam", today=monday).preferred_date == "2026-12-30"


def test_negation_does_not_reschedule():
    extracted = extract_rule_based("Please don't deliver it")
    assert extracted.intent in {"never_ordered", "refuse"}


def test_reschedule_slot_is_tenant_scoped():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        storage = Storage(db_path)
        assert storage.reserve_reschedule_slot("NDR-1", 1, tenant_id="tenant-a")
        assert not storage.reserve_reschedule_slot("NDR-1", 1, tenant_id="tenant-a")
        assert storage.reserve_reschedule_slot("NDR-1", 1, tenant_id="tenant-b")
    finally:
        gc.collect()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.unlink(db_path + suffix)
            except FileNotFoundError:
                pass

@pytest.mark.skipif(
    not os.path.exists("sample_docs/sample_conversations.jsonl"),
    reason="sample data is not in the repository",
)
def test_parser_disabled_eval_score_drops():
    from scripts.eval import run

    enabled = run("fallback", disable_parser=False)
    disabled = run("fallback", disable_parser=True)
    enabled_address = enabled["scores"]["line1"]["accuracy"]
    disabled_address = disabled["scores"].get("line1", {}).get("accuracy", 0.0)
    assert disabled_address < enabled_address


@pytest.mark.parametrize(
    "message",
    [
        "I never ordered this. Cancel it.",
        "अब नहीं चाहिए, वापस ले जाइए।",
        "இந்த பொருள் வேண்டாம், ரிட்டர்ன் செய்யுங்கள்",
    ],
)
def test_clear_refusal_requires_rto_confirmation(message: str):
    sm = NDRStateMachine()
    ctx = CaseContext(
        ndr_id="NDR-RTO",
        attempt_no=1,
        reason_code=ReasonCode.CUSTOMER_REFUSED,
    )
    res = sm.process_intent(
        ctx,
        ExtractedIntent(intent="never_ordered", confidence=0.95),
    )
    assert res.new_state == State.AWAITING_CONFIRM
    assert res.tms_action is None
    assert ctx.pending_action["action"] == "mark_rto"
    assert message


def test_no_at_rto_confirmation_cancels_pending_action():
    sm = NDRStateMachine()
    ctx = CaseContext(
        ndr_id="NDR-RTO",
        attempt_no=1,
        reason_code=ReasonCode.CUSTOMER_REFUSED,
        state=State.AWAITING_CONFIRM,
        pending_action={"action": "mark_rto", "ndr_id": "NDR-RTO", "attempt_no": 1},
    )
    res = sm.process_intent(ctx, ExtractedIntent(intent="deny", confidence=0.95))
    assert res.new_state == State.AWAITING_INPUT
    assert res.tms_action is None
    assert ctx.pending_action is None


@pytest.mark.parametrize(
    ("message", "expected_intent"),
    [
        ("No, don't deliver it", "refuse"),
        ("I don't want this parcel", "refuse"),
        ("Please return the parcel", "never_ordered"),
    ],
)
def test_negated_delivery_messages_are_not_reschedules(message: str, expected_intent: str):
    assert extract_rule_based(message).intent == expected_intent
