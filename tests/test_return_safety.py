from datetime import date

import pytest

from adapters.llm_client import extract_rule_based
from core.state_machine import CaseContext, NDRStateMachine, ReasonCode, State

MONDAY = date(2026, 12, 28)


def turn(ctx, text):
    extracted = extract_rule_based(text, today=MONDAY)
    return NDRStateMachine().process_intent(ctx, extracted, today=MONDAY)


def new_case():
    return CaseContext("N1", 1, ReasonCode.CUSTOMER_NOT_REACHABLE, state=State.AWAITING_INPUT)


@pytest.mark.parametrize("text", [
    "I was not home, I want it tomorrow evening",
    "Don't deliver tomorrow, deliver day after tomorrow morning",
    "मैं घर पर नहीं था, कल शाम को भेज दो",
    "I don't want the evening, morning tomorrow please",
    "Don't deliver it today, deliver tomorrow morning",
    "Don't return the parcel, send it tomorrow evening",
])
def test_delivery_request_is_never_a_return(text):
    ctx = new_case()
    turn(ctx, text)
    assert (ctx.pending_action or {}).get("action") != "mark_rto"


@pytest.mark.parametrize("text", ["no, not correct", "nahi", "नहीं", "nope, cancel that"])
def test_no_at_confirmation_writes_nothing(text):
    ctx = new_case()
    turn(ctx, "tomorrow evening")
    assert turn(ctx, text).tms_action is None


@pytest.mark.parametrize("text", ["I don't want this parcel", "cancel my order"])
def test_clear_refusal_asks_before_return(text):
    ctx = new_case()
    result = turn(ctx, text)
    assert result.reply_key == "confirm_rto"
    assert result.tms_action is None
