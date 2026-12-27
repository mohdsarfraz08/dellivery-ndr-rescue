from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from adapters.llm_client import GeminiIntentExtractor, extract_rule_based, parse_address
from adapters.poller import NDRPoller
from adapters.tms_client import TMSClient
from api.replies import language_of, localize
from core.outbox_worker import OutboxWorker
from core.pii_redactor import PIIRedactor
from core.policy_guard import PolicyGuard
from core.state_machine import CaseContext, ExtractedIntent, NDRStateMachine, ReasonCode, State
from db.storage import Storage

load_dotenv()
logger = logging.getLogger(__name__)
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
    while True:
        try:
            await poller.poll_once()
        except (httpx.HTTPError, RuntimeError, OSError) as exc:
            logger.warning("TMS poll failed: %s", exc)
        await asyncio.sleep(float(os.getenv("TMS_POLL_INTERVAL_SECONDS", "30")))


app = FastAPI(title="Dellivery NDR Rescue API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173",
        ).split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

redactor = PIIRedactor()
state_machine = NDRStateMachine()
llm_extractor = GeminiIntentExtractor()
_eval_clients: dict[str, TMSClient] = {}
_eval_tenants: dict[str, str] = {}
_eval_source_ndrs: dict[str, str] = {}
_eval_intent_log: dict[str, list[dict[str, Any]]] = {}

_REPLY_TEMPLATES: dict[str, str] = {
    "confirm_reschedule": "Please confirm: should we reschedule this delivery for the requested date and slot?",
    "confirm_address": "Please confirm the corrected address and pincode before I update the shipment.",
    "confirm_prepaid": "Please confirm that you want to switch this shipment to prepaid.",
    "confirm_rto": "Please confirm that you want to return this shipment. It will go back to the seller and will not be delivered. Reply yes or no.",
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


def _reply_text(reply_key: str, pending: dict[str, Any] | None) -> str:
    """Name what the customer is approving, so a wrong value can be caught."""
    if pending and reply_key == "confirm_reschedule":
        day = date.fromisoformat(str(pending["delivery_date"]))
        return (
            f"Please confirm: deliver on {day:%A}, {day.day} {day:%B}, "
            f"in the {pending['slot']}? Reply yes or no."
        )
    if pending and reply_key == "confirm_address":
        parts = [str(pending.get("address") or "")]
        if pending.get("landmark"):
            parts.append(f"landmark: {pending['landmark']}")
        parts.append(f"pincode {pending.get('pincode')}")
        return f"Please confirm your new address: {', '.join(parts)}. Reply yes or no."
    return _REPLY_TEMPLATES.get(reply_key, _REPLY_TEMPLATES["safe_fallback"])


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


class AgentMessagePayload(BaseModel):
    message: str


class AdminLoginPayload(BaseModel):
    username: str
    password: str


def _require_console_auth(x_admin_password: str | None = Header(default=None)) -> None:
    configured_password = os.getenv("CONSOLE_PASSWORD", "ndr-admin")
    if x_admin_password != configured_password:
        raise HTTPException(status_code=401, detail="Admin authentication required")


class EvalConversationPayload(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessagePayload(BaseModel):
    text: str

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/admin/login")
def admin_login(payload: AdminLoginPayload) -> dict[str, Any]:
    username = os.getenv("CONSOLE_USERNAME", "admin")
    password = os.getenv("CONSOLE_PASSWORD", "ndr-admin")
    if payload.username != username or payload.password != password:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return {"authenticated": True}


@app.get("/kpis")
def get_kpis(x_admin_password: str | None = Header(default=None)) -> dict[str, Any]:
    _require_console_auth(x_admin_password)
    return storage.get_kpis()


@app.get("/cases")
def list_cases(
    limit: int = 100,
    x_admin_password: str | None = Header(default=None),
) -> list[dict[str, Any]]:
    _require_console_auth(x_admin_password)
    return storage.list_cases(limit=limit)


@app.get("/cases/{ndr_id}")
def get_case_detail(
    ndr_id: str,
    x_admin_password: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_console_auth(x_admin_password)
    case = storage.get_case(ndr_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    return {"case": case, "messages": storage.get_messages(ndr_id)}


@app.post("/cases/{ndr_id}/takeover")
def toggle_takeover(
    ndr_id: str,
    body: TakeoverPayload,
    x_admin_password: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_console_auth(x_admin_password)
    case = storage.get_case(ndr_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    storage.set_human_takeover(ndr_id, body.active)
    return {"ndr_id": ndr_id, "human_takeover": body.active}


@app.post("/cases/{ndr_id}/messages")
def add_agent_message(
    ndr_id: str,
    body: AgentMessagePayload,
    x_admin_password: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_console_auth(x_admin_password)
    case = storage.get_case(ndr_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    if not case.get("human_takeover"):
        raise HTTPException(status_code=409, detail="Human takeover is not active")

    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Message cannot be empty")

    redacted = redactor.redact(message)
    storage.add_message(
        ndr_id,
        sender="agent",
        sanitized_text=redacted.sanitized_text,
        display_text=message,
    )
    return {"ndr_id": ndr_id, "sent": True}


def _eval_enabled() -> bool:
    return os.getenv("EVAL_ENDPOINTS_ENABLED", "false").strip().lower() in {"1", "true", "yes"}


async def _create_conversation(payload: EvalConversationPayload) -> dict[str, Any]:
    client = TMSClient(
        os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net"),
        payload.tms_api_key,
    )
    try:
        ndr = await client.fetch_ndr_by_awb(payload.awb)
    except RuntimeError as exc:
        await client.close()
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    ndr_id = str(ndr["ndr_id"])
    attempt_no = int(ndr.get("attempt_no", 1))
    reason_code = str(ndr.get("reason_code", "CUSTOMER_NOT_REACHABLE"))
    customer = ndr.get("customer")
    address = ndr.get("address")
    tenant_key_hash = hashlib.sha256(payload.tms_api_key.encode("utf-8")).hexdigest()
    conversation_id = "CV-" + hashlib.sha256(
        f"{tenant_key_hash}:{ndr_id}:{payload.awb}:{uuid.uuid4()}".encode()
    ).hexdigest()[:20]
    storage.upsert_case(
        ndr_id=conversation_id,
        awb=payload.awb,
        attempt_no=attempt_no,
        reason_code=reason_code,
        state=State.AWAITING_INPUT.value,
        customer_name=customer.get("name") if isinstance(customer, dict) else None,
        customer_phone=customer.get("phone") if isinstance(customer, dict) else None,
        address_line1=address.get("line1") if isinstance(address, dict) else None,
    )
    _eval_clients[conversation_id] = client
    _eval_tenants[conversation_id] = tenant_key_hash
    _eval_source_ndrs[conversation_id] = ndr_id

    opening = {
        "CUSTOMER_NOT_REACHABLE": "Could we reschedule this delivery? Please share a date and slot.",
        "FUTURE_DELIVERY_REQUESTED": "Please confirm a preferred delivery date and slot.",
        "ADDRESS_ISSUE": "Please share the complete house number, landmark, city, and 6-digit pincode.",
        "COD_NOT_READY": "Would you like to switch this order to prepaid?",
        "CUSTOMER_REFUSED": "Would you still like the shipment to be delivered?",
    }.get(reason_code, "How would you like us to help with this delivery?")
    storage.add_message(conversation_id, "bot", opening, opening)
    return {"conversation_id": conversation_id, "messages": [{"text": opening}]}


async def _send_message(conversation_id: str, payload: EvalMessagePayload) -> dict[str, Any]:
    case = storage.get_case(conversation_id)
    if not case:
        raise HTTPException(status_code=404, detail="Conversation not found")
    client = _eval_clients.get(conversation_id)
    if client is None:
        raise HTTPException(status_code=404, detail="TMS session not found")

    text = payload.text
    earlier = [m["display_text"] for m in storage.get_messages(conversation_id) if m["sender"] == "customer"]
    lang = language_of(text, earlier)
    if PolicyGuard.is_opt_out(text):
        storage.update_case_state(conversation_id, State.OPTED_OUT.value)
        reply = localize("opt_out_confirmed", None, lang) or _REPLY_TEMPLATES["opt_out_confirmed"]
        storage.add_message(conversation_id, "customer", text, text)
        storage.add_message(conversation_id, "bot", reply, reply)
        phone = str(case.get("customer_phone") or "")
        if phone:
            storage.record_opt_out(phone, conversation_id)
        if case.get("awb"):
            await client.opt_out(str(case["awb"]))
        return {"messages": [{"text": reply}]}

    if case.get("human_takeover"):
        storage.add_message(conversation_id, "customer", redactor.redact(text).sanitized_text, text)
        return {"messages": []}

    if case["state"] in {State.RESCUED.value, State.RTO.value, State.OPTED_OUT.value}:
        return {"messages": [{"text": "This shipment has already been resolved."}]}

    ctx = CaseContext(
        ndr_id=conversation_id,
        attempt_no=int(case["attempt_no"]),
        reason_code=ReasonCode(case["reason_code"]),
        state=State(case["state"]),
        language=case.get("language"),
        reminder_sent=bool(case.get("reminder_sent")),
        never_ordered_asked=bool(case.get("never_ordered_asked")),
        pending_action=json.loads(case["pending_action_json"]) if case.get("pending_action_json") else None,
    )
    redacted = redactor.redact(
        text,
        known_name=case.get("customer_name"),
        known_phone=case.get("customer_phone"),
        known_address=case.get("address_line1"),
    )
    storage.add_message(conversation_id, "customer", redacted.sanitized_text, text)

    parsed_address = None if getattr(app.state, "address_parser_disabled", False) else parse_address(text)
    if parsed_address:
        extracted = ExtractedIntent(
            intent="update_address",
            detected_language=case.get("language"),
            new_address=parsed_address["line1"],
            new_landmark=parsed_address["landmark"],
            new_pincode=parsed_address["pincode"],
            confidence=0.95,
        )
    elif getattr(app.state, "address_parser_disabled", False):
        extracted = extract_rule_based(
            redacted.sanitized_text,
            today=getattr(app.state, "eval_today", None),
            use_address_parser=False,
        )
    else:
        try:
            extracted = await llm_extractor.extract(
                redacted.sanitized_text,
                reason_code=ctx.reason_code.value,
                today=getattr(app.state, "eval_today", None),
            )
        except (httpx.HTTPError, RuntimeError, KeyError, json.JSONDecodeError):
            extracted = extract_rule_based(
                redacted.sanitized_text,
                today=getattr(app.state, "eval_today", None),
            )
    if extracted.new_address:
        extracted.new_address = redacted.rehydrate(extracted.new_address)
    if extracted.new_pincode:
        extracted.new_pincode = redacted.rehydrate(extracted.new_pincode)
    _eval_intent_log.setdefault(conversation_id, []).append(
        {
            "text": text,
            "intent": extracted.intent,
            "source": (
                "address_parser"
                if parsed_address
                else "gemini"
                if llm_extractor.api_key
                else "fallback"
            ),
        }
    )

    transition = state_machine.process_intent(
        ctx,
        extracted,
        today=getattr(app.state, "eval_today", None),
    )
    if transition.tms_action and transition.tms_action.get("action") == "pincode_check":
        try:
            pincode_result = await client.check_pincode(str(extracted.new_pincode))
            serviceable = bool(pincode_result.get("serviceable", False))
        except (httpx.HTTPError, RuntimeError):
            serviceable = False
        transition = state_machine.process_intent(
            ctx,
            extracted,
            today=getattr(app.state, "eval_today", None),
            pincode_serviceable=serviceable,
        )

    if transition.tms_action:
        action = transition.tms_action
        awb = str(case["awb"])
        if action["action"] == "reschedule":
            reserved = storage.reserve_reschedule_slot(
                ndr_id=_eval_source_ndrs.get(conversation_id, conversation_id),
                attempt_no=int(action.get("attempt_no", case["attempt_no"])),
                awb=awb,
                tenant_id=_eval_tenants.get(conversation_id, ""),
            )
            if not reserved:
                raw_reply = "This delivery attempt has already been rescheduled."
                storage.update_case_state(
                    conversation_id,
                    State.RESCUED.value,
                    pending_action=None,
                    clear_pending_action=True,
                )
                storage.add_message(conversation_id, "bot", raw_reply, raw_reply)
                return {"messages": [{"text": raw_reply}]}
            await client.reschedule(awb, str(action["delivery_date"]), str(action["slot"]))
        elif action["action"] == "update_address":
            await client.update_address(
                awb,
                str(action["address"]),
                str(action["pincode"]),
                landmark=str(action.get("landmark", "")),
                city=str(action.get("city", "")),
            )
        elif action["action"] == "send_prepaid_link":
            await client.send_prepaid_link(awb)
        elif action["action"] == "mark_rto":
            await client.mark_rto(awb)
        storage.mark_job_done(storage.enqueue_job(conversation_id, action["action"], action))
        storage.mark_case_outcome(conversation_id, action["action"])

    storage.update_case_state(
        conversation_id,
        transition.new_state.value,
        language=ctx.language,
        reminder_sent=ctx.reminder_sent,
        never_ordered_asked=ctx.never_ordered_asked,
        pending_action=ctx.pending_action,
        clear_pending_action=ctx.pending_action is None,
    )
    raw_reply = localize(transition.reply_key, ctx.pending_action, lang) or _reply_text(
        transition.reply_key, ctx.pending_action
    )
    log_text = _REPLY_TEMPLATES.get(transition.reply_key, _REPLY_TEMPLATES["safe_fallback"])
    storage.add_message(conversation_id, "bot", log_text, raw_reply)
    return {"messages": [{"text": raw_reply}]}


@app.post("/api/eval/conversations")
async def create_eval_conversation(payload: EvalConversationPayload) -> dict[str, Any]:
    if not _eval_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return await _create_conversation(payload)


@app.post("/api/eval/conversations/{conversation_id}/messages")
async def send_eval_message(conversation_id: str, payload: EvalMessagePayload) -> dict[str, Any]:
    if not _eval_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return await _send_message(conversation_id, payload)


class ChatStartPayload(BaseModel):
    awb: str


@app.get("/chat")
def chat_page() -> FileResponse:
    return FileResponse(Path(__file__).with_name("chat.html"))


@app.post("/api/chat/start")
async def start_chat(payload: ChatStartPayload) -> dict[str, Any]:
    key = os.getenv("TMS_API_KEY", "")
    return await _create_conversation(EvalConversationPayload(awb=payload.awb, tms_api_key=key))


@app.post("/api/chat/{conversation_id}/messages")
async def chat_message(conversation_id: str, payload: EvalMessagePayload) -> dict[str, Any]:
    return await _send_message(conversation_id, payload)


@app.get("/api/chat/{conversation_id}")
def chat_history(conversation_id: str) -> dict[str, Any]:
    rows = storage.get_messages(conversation_id)
    return {"messages": [{"sender": m["sender"], "text": m["display_text"]} for m in rows]}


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
        pending_action=json.loads(case["pending_action_json"]) if case.get("pending_action_json") else None,
    )

    # 4. Pre-LLM deterministic STOP / opt-out check (₹0 AI cost)
    if PolicyGuard.is_opt_out(payload.message):
        transition = state_machine.handle_opt_out(ctx)
        phone = case.get("customer_phone") or payload.customer_phone or ""
        if phone:
            storage.record_opt_out(phone, payload.ndr_id)
        storage.update_case_state(payload.ndr_id, transition.new_state.value)
        storage.enqueue_job(
            payload.ndr_id,
            "opt_out",
            {"ndr_id": payload.ndr_id, "phone": phone, "awb": case.get("awb") or payload.awb},
        )
        reply = _REPLY_TEMPLATES[transition.reply_key]
        storage.add_message(payload.ndr_id, "bot", reply, reply)
        return {"ndr_id": payload.ndr_id, "state": transition.new_state.value, "reply": reply}

    # 5. Structured LLM extraction on sanitized text only
    parsed_address = parse_address(payload.message)
    if parsed_address:
        extracted = ExtractedIntent(
            intent="update_address",
            detected_language=ctx.language,
            new_address=parsed_address["line1"],
            new_landmark=parsed_address["landmark"],
            new_pincode=parsed_address["pincode"],
            confidence=0.95,
        )
    else:
        try:
            extracted = await llm_extractor.extract(
                redacted.sanitized_text,
                reason_code=ctx.reason_code.value,
                today=getattr(app.state, "eval_today", None),
            )
        except (httpx.HTTPError, RuntimeError, KeyError, json.JSONDecodeError):
            extracted = extract_rule_based(
                redacted.sanitized_text,
                today=getattr(app.state, "eval_today", None),
            )
    if extracted.new_address:
        extracted.new_address = redacted.rehydrate(extracted.new_address)
    if extracted.new_pincode:
        extracted.new_pincode = redacted.rehydrate(extracted.new_pincode)

    # 6. Deterministic state transition
    transition = state_machine.process_intent(
        ctx,
        extracted,
        today=getattr(app.state, "eval_today", None),
    )
    if transition.tms_action and transition.tms_action.get("action") == "pincode_check":
        try:
            tms = getattr(app.state, "tms_client", None)
            if tms is not None:
                pincode_result = await tms.check_pincode(str(extracted.new_pincode))
                serviceable = bool(pincode_result.get("serviceable", False))
            else:
                serviceable = False
        except (httpx.HTTPError, RuntimeError):
            serviceable = False
        transition = state_machine.process_intent(
            ctx,
            extracted,
            today=getattr(app.state, "eval_today", None),
            pincode_serviceable=serviceable,
        )
    persisted_state = transition.new_state
    if transition.tms_action and transition.tms_action.get("action") not in {"pincode_check"}:
        persisted_state = State.WRITE_PENDING
    storage.update_case_state(
        payload.ndr_id,
        persisted_state.value,
        language=ctx.language,
        reminder_sent=ctx.reminder_sent,
        never_ordered_asked=ctx.never_ordered_asked,
        pending_action=ctx.pending_action,
        clear_pending_action=ctx.pending_action is None,
    )

    if transition.tms_action:
        action_name = str(transition.tms_action["action"])
        if action_name != "pincode_check":
            action_payload = dict(transition.tms_action)
            action_payload["awb"] = case.get("awb") or payload.awb
            if action_name == "reschedule":
                storage.reserve_reschedule_slot(
                    payload.ndr_id,
                    int(action_payload.get("attempt_no", payload.attempt_no)),
                    str(action_payload["awb"] or ""),
                )
            storage.enqueue_job(payload.ndr_id, action_name, action_payload)

    # 7. Post-LLM policy guard check on outgoing message
    raw_reply = _reply_text(transition.reply_key, ctx.pending_action)
    log_text = _REPLY_TEMPLATES.get(transition.reply_key, _REPLY_TEMPLATES["safe_fallback"])
    guard = PolicyGuard.validate_outgoing_message(raw_reply)
    safe_reply = raw_reply if guard.is_safe else _REPLY_TEMPLATES["safe_fallback"]
    storage.add_message(payload.ndr_id, "bot", log_text, safe_reply)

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
