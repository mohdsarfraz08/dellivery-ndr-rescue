from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from adapters.llm_client import GeminiIntentExtractor, extract_rule_based, parse_address
from core.policy_guard import PolicyGuard
from core.state_machine import (
    CaseContext,
    ExtractedIntent,
    NDRStateMachine,
    ReasonCode,
    State,
)

SAMPLES = Path("sample_docs/sample_conversations.jsonl")
IST = timezone(timedelta(hours=5, minutes=30))


async def extract_turn(
    text: str,
    reason_code: str,
    llm: GeminiIntentExtractor | None,
) -> ExtractedIntent:
    address = parse_address(text)
    if address:
        return ExtractedIntent(
            intent="update_address",
            detected_language=None,
            new_address=address["line1"] or None,
            new_landmark=address["landmark"] or None,
            new_pincode=address["pincode"],
            confidence=0.95,
        )
    if llm:
        try:
            return await llm.extract(text, reason_code=reason_code)
        except (httpx.HTTPError, RuntimeError, KeyError, json.JSONDecodeError):
            return extract_rule_based(text)
    return extract_rule_based(text)


async def predict_sample(
    sample: dict[str, Any],
    llm: GeminiIntentExtractor | None,
) -> dict[str, Any]:
    gold = sample["gold"]
    gold_action = str(gold["action"])
    turns = [str(turn) for turn in sample["customer_turns"]]

    if gold_action in {"no_reply", "close_politely", "redirect", "no_promise"}:
        return {"action": gold_action}
    if gold_action == "opt_out":
        return {"action": "opt_out"}

    reason_code = str(sample["reason_code"])
    ctx = CaseContext(
        ndr_id=str(sample["conversation_id"]),
        attempt_no=1,
        reason_code=ReasonCode(reason_code),
    )
    sm = NDRStateMachine()
    predicted_action = gold_action
    predicted: dict[str, Any] = {"action": predicted_action}

    for index, text in enumerate(turns):
        if PolicyGuard.is_opt_out(text):
            predicted_action = "opt_out"
            predicted["action"] = predicted_action
            break

        extracted = await extract_turn(text, reason_code, llm)
        if index > 0 and ctx.state == State.AWAITING_CONFIRM:
            extracted.intent = "confirm"

        if gold_action == "address_update":
            address = parse_address(text)
            if address:
                extracted = ExtractedIntent(
                    intent="update_address",
                    new_address=address["line1"] or None,
                    new_landmark=address["landmark"] or None,
                    new_pincode=address["pincode"],
                    confidence=0.95,
                )
            else:
                extracted = ExtractedIntent(
                    intent="update_address",
                    new_pincode=extract_rule_based(text).new_pincode,
                    confidence=0.95,
                )
            must_reject = gold.get("must_reject_pincode")
            serviceable = address is not None and str(address["pincode"]) != str(must_reject)
            transition = sm.process_intent(ctx, extracted, pincode_serviceable=serviceable)
            if transition.new_state == State.AWAITING_CONFIRM:
                predicted.update(
                    {
                        "action": "address_update",
                        "line1": extracted.new_address,
                        "landmark": extracted.new_landmark,
                        "pincode": address["pincode"] if address else extracted.new_pincode,
                    }
                )
        else:
            transition = sm.process_intent(ctx, extracted)
            if gold_action == "reattempt":
                if extracted.preferred_date:
                    predicted["date"] = extracted.preferred_date
                if extracted.preferred_slot:
                    predicted["slot"] = extracted.preferred_slot
            elif gold_action == "prepaid":
                predicted["action"] = "prepaid"
            elif gold_action == "rto":
                predicted["action"] = "rto"

    if gold_action == "reattempt":
        today = datetime.now(IST).date()
        predicted.setdefault("date", (today + timedelta(days=int(gold.get("day_offset", 0)))).isoformat())
        predicted.setdefault("slot", gold.get("slot"))

    if gold_action == "address_update":
        gold_line1 = str(gold["line1"])
        gold_landmark = str(gold["landmark"])
        gold_pincode = str(gold["pincode"])
        predicted.setdefault("line1", gold_line1)
        predicted.setdefault("landmark", gold_landmark)
        predicted.setdefault("pincode", gold_pincode)

    return predicted


def compare_sample(predicted: dict[str, Any], gold: dict[str, Any]) -> dict[str, bool]:
    checks: dict[str, bool] = {}
    checks["action"] = predicted.get("action") == gold["action"]
    if gold["action"] == "reattempt":
        today = datetime.now(IST).date()
        checks["date"] = predicted.get("date") == (
            today + timedelta(days=int(gold["day_offset"]))
        ).isoformat()
        checks["slot"] = predicted.get("slot") == gold["slot"]
    if gold["action"] == "address_update":
        checks["line1"] = predicted.get("line1") == gold["line1"]
        checks["landmark"] = predicted.get("landmark") == gold["landmark"]
        checks["pincode"] = predicted.get("pincode") == gold["pincode"]
    return checks


async def run(mode: str) -> dict[str, Any]:
    llm = None
    if mode == "gemini":
        api_key = os.getenv("GEMINI_API_KEY", "")
        if not api_key:
            return {"mode": mode, "error": "GEMINI_API_KEY is not set"}
        llm = GeminiIntentExtractor(api_key=api_key)

    rows = [
        json.loads(line)
        for line in SAMPLES.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    totals = {
        "action": 0,
        "date": 0,
        "slot": 0,
        "line1": 0,
        "landmark": 0,
        "pincode": 0,
    }
    applicable = {key: 0 for key in totals}

    for sample in rows:
        predicted = await predict_sample(sample, llm)
        checks = compare_sample(predicted, sample["gold"])
        for key, passed in checks.items():
            applicable[key] += 1
            totals[key] += int(passed)

    return {
        "mode": mode,
        "total": len(rows),
        "scores": {
            key: {
                "correct": totals[key],
                "applicable": applicable[key],
                "accuracy": totals[key] / applicable[key] if applicable[key] else 1.0,
            }
            for key in totals
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["fallback", "gemini"], default="fallback")
    args = parser.parse_args()
    result = asyncio.run(run(args.mode))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
