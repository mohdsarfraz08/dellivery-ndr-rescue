from __future__ import annotations
from dotenv import load_dotenv

import os
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from adapters.llm_client import GeminiIntentExtractor
from core.pii_redactor import PIIRedactor
from core.policy_guard import PolicyGuard
from core.state_machine import CaseContext, NDRStateMachine, ReasonCode, State
from db.storage import Storage

load_dotenv()
app = FastAPI(title="Dellivery NDR Rescue API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

storage = Storage(os.getenv("DB_PATH", "ndr_rescue.db"))
redactor = PIIRedactor()
state_machine = NDRStateMachine()
llm_extractor = GeminiIntentExtractor()

_REPLY_TEMPLATES: dict[str, str] = {
    "opt_out_confirmed": "You have been opted out of further delivery messages. Thank you.",
    "reminder_nudge": "Hi, please reply with your preferred delivery date (within 3 days, excluding Sunday) and slot (morning/afternoon/evening).",
    "escalate_no_reply": "We didn't hear back, so a support agent from our team will reach out shortly.",
    "escalate_abuse": "We're sorry for the frustration. Connecting you with a support specialist now.",
    "escalate_human": "Let me connect you with our Gurugram NDR support desk to assist you further.",
    "ask_family_member": "Did a family member or someone at your address place this order?",
    "rto_confirmed": "Understood. We have marked this shipment for return to origin (RTO).",
    "ask_address_details": "Please share your complete house/flat number, landmark, and 6-digit pincode.",
    "checking_pincode": "Checking serviceability for your updated pincode...",
    "escalate_unserviceable_pincode": "That pincode is currently outside our delivery zone. Escalating to our support desk.",
    "address_updated": "Your delivery address has been updated and queued for re-attempt.",
    "prepaid_link_sent": "A prepaid payment link is on its way to you. Once paid, we'll re-attempt delivery.",
    "ask_valid_date_missing_date": "Please share a preferred delivery date (today to next 3 days, excluding Sunday).",
    "ask_valid_date_invalid_date_format": "I couldn't read that date. Please reply with a date in YYYY-MM-DD format.",
    "ask_valid_date_date_out_of_window": "We can only reschedule between today and the next 3 days. Which date works?",
    "ask_valid_date_sunday_not_allowed": "Sundays are unavailable for delivery. Please pick another day within the next 3 days.",
    "ask_valid_slot": "Please choose a delivery slot: morning, afternoon, or evening.",
    "reschedule_confirmed": "Done! Your delivery has been rescheduled and queued with our courier partner.",
    "safe_fallback": "Thank you for your reply. Our Gurugram support desk will assist you with the next steps.",
}


class ChatWebhookPayload(BaseModel):
    ndr_id: str
    message: str
    attempt_no: int = 1
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    customer_name: str | None = None
    customer_phone: str | None = None
    address_line1: str | None = None


class TakeoverPayload(BaseModel):
    active: bool

@app.get("/")
def root() -> dict[str, str]:
    return {"status": "ok", "docs": "/docs"}

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/kpis")
def get_kpis() -> dict[str, Any]:
    return storage.get_kpis()


@app.get("/cases")
def list_cases(limit: int = 100) -> list[dict[str, Any]]:
    return storage.list_cases(limit=limit)


@app.get("/cases/{ndr_id}")
def get_case_detail(ndr_id: str) -> dict[str, Any]:
    case = storage.get_case(ndr_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    return {"case": case, "messages": storage.get_messages(ndr_id)}


@app.post("/cases/{ndr_id}/takeover")
def toggle_takeover(ndr_id: str, body: TakeoverPayload) -> dict[str, Any]:
    case = storage.get_case(ndr_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    storage.set_human_takeover(ndr_id, body.active)
    return {"ndr_id": ndr_id, "human_takeover": body.active}


@app.post("/webhook/chat")
async def chat_webhook(payload: ChatWebhookPayload) -> dict[str, Any]:
    # 1. Ensure case exists in SQLite
    case = storage.get_case(payload.ndr_id)
    if not case:
        storage.upsert_case(
            ndr_id=payload.ndr_id,
            attempt_no=payload.attempt_no,
            reason_code=payload.reason_code,
            state=State.AWAITING_INPUT.value,
            customer_name=payload.customer_name,
            customer_phone=payload.customer_phone,
            address_line1=payload.address_line1,
        )
        case = storage.get_case(payload.ndr_id)

    assert case is not None

    # 2. Respect active human takeover
    if case.get("human_takeover"):
        storage.add_message(payload.ndr_id, "customer", payload.message, payload.message)
        return {"ndr_id": payload.ndr_id, "state": case["state"], "reply": None, "human_takeover": True}

    # 3. Redact PII before logging sanitized text or calling any LLM
    redacted = redactor.redact(
        payload.message,
        known_name=case.get("customer_name") or payload.customer_name,
        known_phone=case.get("customer_phone") or payload.customer_phone,
        known_address=case.get("address_line1") or payload.address_line1,
    )
    storage.add_message(payload.ndr_id, "customer", redacted.sanitized_text, payload.message)

    ctx = CaseContext(
        ndr_id=payload.ndr_id,
        attempt_no=int(case["attempt_no"]),
        reason_code=ReasonCode(case["reason_code"]),
        state=State(case["state"]),
        language=case.get("language"),
        reminder_sent=bool(case.get("reminder_sent")),
        never_ordered_asked=bool(case.get("never_ordered_asked")),
    )

    # 4. Pre-LLM deterministic STOP / opt-out check (₹0 AI cost)
    if PolicyGuard.is_opt_out(payload.message):
        transition = state_machine.handle_opt_out(ctx)
        phone = case.get("customer_phone") or payload.customer_phone or ""
        if phone:
            storage.record_opt_out(phone, payload.ndr_id)
        storage.update_case_state(payload.ndr_id, transition.new_state.value)
        storage.enqueue_job(payload.ndr_id, "opt_out", {"ndr_id": payload.ndr_id, "phone": phone})
        reply = _REPLY_TEMPLATES[transition.reply_key]
        storage.add_message(payload.ndr_id, "bot", reply, reply)
        return {"ndr_id": payload.ndr_id, "state": transition.new_state.value, "reply": reply}

    # 5. Structured LLM extraction on sanitized text only
    extracted = await llm_extractor.extract(redacted.sanitized_text, reason_code=ctx.reason_code.value)
    if extracted.new_address:
        extracted.new_address = redacted.rehydrate(extracted.new_address)
    if extracted.new_pincode:
        extracted.new_pincode = redacted.rehydrate(extracted.new_pincode)

    # 6. Deterministic state transition
    transition = state_machine.process_intent(ctx, extracted)
    storage.update_case_state(
        payload.ndr_id,
        transition.new_state.value,
        language=ctx.language,
        reminder_sent=ctx.reminder_sent,
        never_ordered_asked=ctx.never_ordered_asked,
    )

    if transition.tms_action:
        action_name = str(transition.tms_action["action"])
        if action_name != "pincode_check":
            storage.enqueue_job(payload.ndr_id, action_name, transition.tms_action)

    # 7. Post-LLM policy guard check on outgoing message
    raw_reply = _REPLY_TEMPLATES.get(transition.reply_key, _REPLY_TEMPLATES["safe_fallback"])
    guard = PolicyGuard.validate_outgoing_message(raw_reply)
    safe_reply = raw_reply if guard.is_safe else _REPLY_TEMPLATES["safe_fallback"]
    storage.add_message(payload.ndr_id, "bot", safe_reply, safe_reply)

    return {
        "ndr_id": payload.ndr_id,
        "state": transition.new_state.value,
        "language": ctx.language,
        "reply": safe_reply,
        "tms_action": transition.tms_action,
    }
