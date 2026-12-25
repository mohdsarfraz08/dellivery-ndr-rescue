from __future__ import annotations

import os
import asyncio
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from adapters.llm_client import GeminiIntentExtractor, extract_rule_based
from core.pii_redactor import PIIRedactor
from core.policy_guard import PolicyGuard
from core.state_machine import CaseContext, NDRStateMachine, ReasonCode, State
from db.storage import Storage
from adapters.tms_client import TMSClient
from adapters.poller import NDRPoller
from core.outbox_worker import OutboxWorker

load_dotenv()
storage = Storage(os.getenv("DB_PATH", "ndr_rescue.db"))

@asynccontextmanager
async def lifespan(app: FastAPI):
    tms_client = TMSClient(
        os.getenv("TMS_BASE_URL", "http://localhost:8080"),
        os.getenv("TMS_API_KEY", ""),
    )
    def on_new_event(event: dict[str, Any]) -> None:
        storage.upsert_case(
            ndr_id=str(event["ndr_id"]),
            attempt_no=int(event.get("attempt_no", 1)),
            reason_code=str(event.get("reason_code", "CUSTOMER_NOT_REACHABLE")),
            state=State.AWAITING_INPUT.value,
            customer_name=(event.get("customer") or {}).get("name") if isinstance(event.get("customer"), dict) else None,
            customer_phone=(event.get("customer") or {}).get("phone") if isinstance(event.get("customer"), dict) else None,
            address_line1=(event.get("address") or {}).get("line1") if isinstance(event.get("address"), dict) else None,
            awb=str(event.get("awb")) if event.get("awb") else None,
        )

    poller = NDRPoller(tms_client, on_new_event=on_new_event, storage=storage)
    worker = OutboxWorker(storage, tms_client)
    poll_task = asyncio.create_task(_poll_forever(poller))
    worker_task = asyncio.create_task(worker.run_forever())
    app.state.tms_client = tms_client
    try:
        yield
    finally:
        poller._seen.clear()
        worker.stop()
        poll_task.cancel()
        worker_task.cancel()
        await tms_client.close()


async def _poll_forever(poller: NDRPoller) -> None:
    import asyncio
    while True:
        try:
            await poller.poll_once()
        except Exception:
            pass
        await asyncio.sleep(float(os.getenv("TMS_POLL_INTERVAL_SECONDS", "30")))


app = FastAPI(title="Dellivery NDR Rescue API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in os.getenv("CORS_ORIGINS", "*").split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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
    awb: str | None = None
    message: str
    attempt_no: int = 1
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    customer_name: str | None = None
    customer_phone: str | None = None
    address_line1: str | None = None


class TakeoverPayload(BaseModel):
    active: bool


class EvalConversationPayload(BaseModel):
    ndr_id: str
    awb: str | None = None
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    attempt_no: int = 1
    customer_name: str | None = None
    customer_phone: str | None = None
    address_line1: str | None = None


class EvalMessagePayload(BaseModel):
    message: str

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


def _eval_enabled() -> bool:
    return os.getenv("EVAL_ENDPOINTS_ENABLED", "false").strip().lower() in {"1", "true", "yes"}


@app.post("/api/eval/conversations")
async def create_eval_conversation(payload: EvalConversationPayload) -> dict[str, Any]:
    if not _eval_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    storage.upsert_case(
        ndr_id=payload.ndr_id,
        attempt_no=payload.attempt_no,
        reason_code=payload.reason_code,
        state=State.AWAITING_INPUT.value,
        customer_name=payload.customer_name,
        customer_phone=payload.customer_phone,
        address_line1=payload.address_line1,
        awb=payload.awb,
        awb=payload.awb,
    )
    return {"id": payload.ndr_id, "ndr_id": payload.ndr_id, "state": State.AWAITING_INPUT.value}


@app.post("/api/eval/conversations/{conversation_id}/messages")
async def send_eval_message(conversation_id: str, payload: EvalMessagePayload) -> dict[str, Any]:
    if not _eval_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    case = storage.get_case(conversation_id)
    if not case:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return await chat_webhook(
        ChatWebhookPayload(
            ndr_id=conversation_id,
            message=payload.message,
            attempt_no=int(case["attempt_no"]),
            reason_code=str(case["reason_code"]),
        )
    )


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

    # 2. Respect opt-outs and active human takeover
    phone = case.get("customer_phone") or payload.customer_phone or ""
    if phone and storage.is_phone_opted_out(phone):
        storage.add_message(payload.ndr_id, "customer", payload.message, payload.message)
        return {"ndr_id": payload.ndr_id, "state": State.OPTED_OUT.value, "reply": None, "opted_out": True}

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
    try:
        extracted = await llm_extractor.extract(
            redacted.sanitized_text,
            reason_code=ctx.reason_code.value,
        )
    except Exception:
        extracted = extract_rule_based(redacted.sanitized_text)
    if extracted.new_address:
        extracted.new_address = redacted.rehydrate(extracted.new_address)
    if extracted.new_pincode:
        extracted.new_pincode = redacted.rehydrate(extracted.new_pincode)

    # 6. Deterministic state transition
    transition = state_machine.process_intent(ctx, extracted)
    persisted_state = transition.new_state
    if transition.tms_action and transition.tms_action.get("action") not in {"pincode_check"}:
        persisted_state = State.WRITE_PENDING
    storage.update_case_state(
        payload.ndr_id,
        persisted_state.value,
        language=ctx.language,
        reminder_sent=ctx.reminder_sent,
        never_ordered_asked=ctx.never_ordered_asked,
    )

    if transition.tms_action:
        action_name = str(transition.tms_action["action"])
        if action_name != "pincode_check":
            action_payload = dict(transition.tms_action)
            action_payload["awb"] = case.get("awb") or payload.awb
            storage.enqueue_job(payload.ndr_id, action_name, action_payload)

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


_frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _frontend_dist.exists():
    app.mount("/", StaticFiles(directory=str(_frontend_dist), html=True), name="frontend")
