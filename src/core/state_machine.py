from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from typing import Any


class State(str, Enum):
    INITIATED = "INITIATED"
    AWAITING_INPUT = "AWAITING_INPUT"
    AWAITING_CONFIRM = "AWAITING_CONFIRM"
    VALIDATING = "VALIDATING"
    WRITE_PENDING = "WRITE_PENDING"
    RESCUED = "RESCUED"
    RTO = "RTO"
    OPTED_OUT = "OPTED_OUT"
    ESCALATED = "ESCALATED"


class ReasonCode(str, Enum):
    CUSTOMER_NOT_REACHABLE = "CUSTOMER_NOT_REACHABLE"
    FUTURE_DELIVERY_REQUESTED = "FUTURE_DELIVERY_REQUESTED"
    ADDRESS_ISSUE = "ADDRESS_ISSUE"
    COD_NOT_READY = "COD_NOT_READY"
    CUSTOMER_REFUSED = "CUSTOMER_REFUSED"


VALID_SLOTS = {"morning", "afternoon", "evening"}


@dataclass
class ExtractedIntent:
    """Structured output contract returned by the LLM extractor."""

    intent: str  # reschedule | update_address | prepaid_link | refuse | never_ordered | abuse | unclear
    detected_language: str | None = None  # en | hi | hinglish | ta
    preferred_date: str | None = None  # YYYY-MM-DD
    preferred_slot: str | None = None  # morning | afternoon | evening
    new_address: str | None = None
    new_landmark: str | None = None
    new_city: str | None = None
    new_pincode: str | None = None
    confidence: float = 0.0


@dataclass
class CaseContext:
    ndr_id: str
    attempt_no: int
    reason_code: ReasonCode
    state: State = State.INITIATED
    language: str | None = None
    reminder_sent: bool = False
    never_ordered_asked: bool = False
    pending_action: dict[str, Any] | None = None
    history: list[str] = field(default_factory=list)


@dataclass
class TransitionResult:
    new_state: State
    reply_key: str  # template key for the outbound message
    tms_action: dict[str, Any] | None = None
    reason: str | None = None


def validate_delivery_date(raw_date: str | None, today: date | None = None) -> tuple[bool, str | None]:
    """Enforce [today, today + 3 days] and strict Sunday ban."""
    if not raw_date:
        return False, "missing_date"
    try:
        target = date.fromisoformat(raw_date)
    except ValueError:
        return False, "invalid_date_format"

    base = today or datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    if target < base or target > base + timedelta(days=3):
        return False, "date_out_of_window"
    if target.weekday() == 6:  # Sunday
        return False, "sunday_not_allowed"
    return True, None


class NDRStateMachine:
    """Deterministic state transitions for all 5 NDR reason codes."""

    def handle_opt_out(self, ctx: CaseContext) -> TransitionResult:
        ctx.state = State.OPTED_OUT
        ctx.pending_action = {"action": "opt_out", "ndr_id": ctx.ndr_id}
        return TransitionResult(
            new_state=State.OPTED_OUT,
            reply_key="opt_out_confirmed",
            tms_action=ctx.pending_action,
        )

    def handle_timeout(self, ctx: CaseContext) -> TransitionResult:
        if not ctx.reminder_sent:
            ctx.reminder_sent = True
            ctx.state = State.AWAITING_INPUT
            return TransitionResult(new_state=State.AWAITING_INPUT, reply_key="reminder_nudge")
        ctx.state = State.ESCALATED
        return TransitionResult(
            new_state=State.ESCALATED,
            reply_key="escalate_no_reply",
            reason="no_reply_after_reminder",
        )

    def process_intent(
        self,
        ctx: CaseContext,
        extracted: ExtractedIntent,
        *,
        today: date | None = None,
        pincode_serviceable: bool | None = None,
    ) -> TransitionResult:
        # Lock language on first customer reply
        if ctx.language is None and extracted.detected_language:
            ctx.language = extracted.detected_language

        # A customer who names a delivery day or slot wants the parcel.
        if extracted.intent in {"refuse", "never_ordered"} and (
            extracted.preferred_date or extracted.preferred_slot
        ):
            extracted.intent = "reschedule"

        if ctx.state == State.AWAITING_CONFIRM:
            confirm_intent = extracted.intent in {"confirm", "yes"}
            deny_intent = extracted.intent in {"deny", "no"}
            if confirm_intent:
                action = ctx.pending_action
                if action:
                    ctx.state = State.WRITE_PENDING
                    ctx.pending_action = None
                    reply_key = {
                        "reschedule": "reschedule_confirmed",
                        "update_address": "address_updated",
                        "send_prepaid_link": "prepaid_link_sent",
                        "mark_rto": "rto_confirmed",
                    }.get(action["action"], "safe_fallback")
                    return TransitionResult(
                        new_state=State.WRITE_PENDING,
                        reply_key=reply_key,
                        tms_action=action,
                    )
            if deny_intent:
                ctx.pending_action = None
                ctx.state = State.AWAITING_INPUT
                if extracted.preferred_date or extracted.preferred_slot:
                    # "No, make it morning": ask about the new request.
                    extracted.intent = "reschedule"
                else:
                    return TransitionResult(
                    new_state=State.AWAITING_INPUT,
                    reply_key="safe_fallback",
                )

        # Abuse: one polite closing message, then escalate
        if extracted.intent == "abuse":
            ctx.state = State.ESCALATED
            return TransitionResult(
                new_state=State.ESCALATED,
                reply_key="escalate_abuse",
                reason="abusive_language",
            )

        # Low confidence or unclear intent
        if extracted.confidence < 0.6 or extracted.intent == "unclear":
            ctx.state = State.ESCALATED
            return TransitionResult(
                new_state=State.ESCALATED,
                reply_key="escalate_human",
                reason="low_confidence",
            )

        # Refusal / Never ordered flow
        if ctx.reason_code == ReasonCode.CUSTOMER_REFUSED or extracted.intent in {"refuse", "never_ordered"}:
            if extracted.intent in {"accept_delivery", "wants_delivery", "reschedule"}:
                ctx.reason_code = ReasonCode.CUSTOMER_NOT_REACHABLE
                ctx.state = State.AWAITING_INPUT
            if extracted.intent == "never_ordered" and not ctx.never_ordered_asked:
                ctx.never_ordered_asked = True
                ctx.state = State.AWAITING_CONFIRM
                ctx.pending_action = {
                    "action": "mark_rto",
                    "ndr_id": ctx.ndr_id,
                    "attempt_no": ctx.attempt_no,
                }
                return TransitionResult(
                    new_state=State.AWAITING_CONFIRM,
                    reply_key="confirm_rto",
                )
            if extracted.intent == "refuse":
                ctx.state = State.AWAITING_CONFIRM
                ctx.pending_action = {
                    "action": "mark_rto",
                    "ndr_id": ctx.ndr_id,
                    "attempt_no": ctx.attempt_no,
                }
                return TransitionResult(
                    new_state=State.AWAITING_CONFIRM,
                    reply_key="confirm_rto",
                )

        # Address issue flow
        if ctx.reason_code == ReasonCode.ADDRESS_ISSUE or extracted.intent == "update_address":
            if ctx.pending_action and ctx.pending_action.get("action") == "update_address":
                if not extracted.new_address:
                    extracted.new_address = ctx.pending_action.get("address")
                if not extracted.new_landmark:
                    extracted.new_landmark = ctx.pending_action.get("landmark")
                if not extracted.new_pincode:
                    extracted.new_pincode = ctx.pending_action.get("pincode")
                if not extracted.new_city:
                    extracted.new_city = ctx.pending_action.get("city")
            if not extracted.new_address or not extracted.new_pincode:
                ctx.state = State.AWAITING_INPUT
                return TransitionResult(new_state=State.AWAITING_INPUT, reply_key="ask_address_details")
            if pincode_serviceable is None:
                ctx.state = State.VALIDATING
                return TransitionResult(
                    new_state=State.VALIDATING,
                    reply_key="checking_pincode",
                    tms_action={"action": "pincode_check", "pincode": extracted.new_pincode},
                )
            if not pincode_serviceable:
                ctx.state = State.AWAITING_INPUT
                ctx.pending_action = {
                    "action": "update_address",
                    "ndr_id": ctx.ndr_id,
                    "attempt_no": ctx.attempt_no,
                    "address": extracted.new_address,
                    "pincode": extracted.new_pincode,
                    "landmark": extracted.new_landmark or "",
                    "city": extracted.new_city or "",
                }
                return TransitionResult(
                    new_state=State.AWAITING_INPUT,
                    reply_key="ask_address_details",
                    reason="unserviceable_pincode",
                )
            ctx.state = State.AWAITING_CONFIRM
            ctx.pending_action = {
                "action": "update_address",
                "ndr_id": ctx.ndr_id,
                "attempt_no": ctx.attempt_no,
                "address": extracted.new_address,
                "pincode": extracted.new_pincode,
                "landmark": extracted.new_landmark or "",
                "city": extracted.new_city or "",
            }
            return TransitionResult(
                new_state=State.AWAITING_CONFIRM,
                reply_key="confirm_address",
                reason="confirm_address",
            )

        # COD not ready -> prepaid link option
        if ctx.reason_code == ReasonCode.COD_NOT_READY and extracted.intent == "prepaid_link":
            ctx.state = State.AWAITING_CONFIRM
            ctx.pending_action = {"action": "send_prepaid_link", "ndr_id": ctx.ndr_id}
            return TransitionResult(
                new_state=State.AWAITING_CONFIRM,
                reply_key="confirm_prepaid",
            )

        # Default reschedule flow (CUSTOMER_NOT_REACHABLE, FUTURE_DELIVERY_REQUESTED, COD_NOT_READY reschedule)
        ok, err = validate_delivery_date(extracted.preferred_date, today=today)
        if not ok:
            ctx.state = State.AWAITING_INPUT
            return TransitionResult(new_state=State.AWAITING_INPUT, reply_key=f"ask_valid_date_{err}")

        slot = (extracted.preferred_slot or "").lower()
        if slot not in VALID_SLOTS:
            ctx.state = State.AWAITING_INPUT
            return TransitionResult(new_state=State.AWAITING_INPUT, reply_key="ask_valid_slot")

        ctx.state = State.AWAITING_CONFIRM
        ctx.pending_action = {
            "action": "reschedule",
            "ndr_id": ctx.ndr_id,
            "attempt_no": ctx.attempt_no,
            "delivery_date": extracted.preferred_date,
            "slot": slot,
        }
        return TransitionResult(
            new_state=State.AWAITING_CONFIRM,
            reply_key="confirm_reschedule",
        )
