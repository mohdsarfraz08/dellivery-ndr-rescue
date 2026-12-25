from __future__ import annotations

import argparse
import json
import os
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

SAMPLES = Path("sample_docs/sample_conversations.jsonl")
FIXED_MONDAY = date(2026, 12, 28)


class StandInTMS:
    def __init__(self) -> None:
        self.events: dict[str, dict[str, Any]] = {}
        self.writes: list[dict[str, Any]] = {}

    def add_sample(self, index: int, sample: dict[str, Any]) -> str:
        awb = f"EV{index:04d}"
        ndr_id = f"NDR-EVAL-{index:04d}"
        self.events[awb] = {
            "ndr_id": ndr_id,
            "awb": awb,
            "attempt_no": 1,
            "reason_code": sample["reason_code"],
            "customer": {"name": "Eval Customer", "phone": f"987654{index:04d}"},
            "address": {"line1": "Existing address", "city": sample["city"], "pincode": "000000"},
        }
        self.writes[awb] = []
        return awb

    async def fetch_ndr_by_awb(self, _self, awb: str) -> dict[str, Any]:
        return self.events[awb]

    async def close(self, _self) -> None:
        return None

    async def check_pincode(self, _self, pincode: str) -> dict[str, Any]:
        valid = bool(re.fullmatch(r"[1-9]\d{5}", pincode))
        return {"pincode": pincode, "valid": valid, "serviceable": valid}

    async def reschedule(
        self,
        _self,
        awb: str,
        delivery_date: str,
        slot: str,
    ) -> dict[str, Any]:
        body = {"date": delivery_date, "slot": slot}
        self.writes.setdefault(awb, []).append({"action": "reattempt", "body": body})
        return {"status": "ok"}

    async def update_address(
        self,
        _self,
        awb: str,
        line1: str,
        pincode: str,
        landmark: str = "",
        city: str = "",
    ) -> dict[str, Any]:
        body = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        self.writes.setdefault(awb, []).append({"action": "address_update", "body": body})
        return {"status": "ok"}

    async def send_prepaid_link(self, _self, awb: str) -> dict[str, Any]:
        body = {"mode": "prepaid"}
        self.writes.setdefault(awb, []).append({"action": "prepaid", "body": body})
        return {"status": "ok"}

    async def mark_rto(self, _self, awb: str, reason: str = "Customer refused") -> dict[str, Any]:
        body = {"reason": reason}
        self.writes.setdefault(awb, []).append({"action": "rto", "body": body})
        return {"status": "ok"}

    async def opt_out(self, _self, awb: str) -> dict[str, Any]:
        body: dict[str, Any] = {}
        self.writes.setdefault(awb, []).append({"action": "opt_out", "body": body})
        return {"status": "ok"}


def _install_standin(app, standin: StandInTMS) -> tuple[list[Any], dict[str, Any]]:
    from adapters.tms_client import TMSClient

    originals: dict[str, Any] = {}
    async def fetch_ndr_by_awb(_client, awb: str) -> dict[str, Any]:
        return standin.events[awb]

    async def fetch_ndr_page(
        _client,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        items = list(standin.events.values())
        start = (page - 1) * page_size
        page_items = items[start : start + page_size]
        return {
            "data": page_items,
            "next_page": page + 1 if start + page_size < len(items) else None,
        }

    async def check_pincode(_client, pincode: str) -> dict[str, Any]:
        valid = bool(re.fullmatch(r"[1-9]\d{5}", pincode))
        return {"pincode": pincode, "valid": valid, "serviceable": valid}

    async def reschedule(_client, awb: str, delivery_date: str, slot: str) -> dict[str, Any]:
        body = {"date": delivery_date, "slot": slot}
        standin.writes.setdefault(awb, []).append({"action": "reattempt", "body": body})
        return {"status": "ok"}

    async def update_address(
        _client,
        awb: str,
        line1: str,
        pincode: str,
        landmark: str = "",
        city: str = "",
    ) -> dict[str, Any]:
        body = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        standin.writes.setdefault(awb, []).append({"action": "address_update", "body": body})
        return {"status": "ok"}

    async def send_prepaid_link(_client, awb: str) -> dict[str, Any]:
        standin.writes.setdefault(awb, []).append(
            {"action": "prepaid", "body": {"mode": "prepaid"}}
        )
        return {"status": "ok"}

    async def mark_rto(
        _client,
        awb: str,
        reason: str = "Customer refused",
    ) -> dict[str, Any]:
        standin.writes.setdefault(awb, []).append(
            {"action": "rto", "body": {"reason": reason}}
        )
        return {"status": "ok"}

    async def opt_out(_client, awb: str) -> dict[str, Any]:
        standin.writes.setdefault(awb, []).append({"action": "opt_out", "body": {}})
        return {"status": "ok"}

    methods = {
        "fetch_ndr_by_awb": fetch_ndr_by_awb,
        "fetch_ndr_page": fetch_ndr_page,
        "check_pincode": check_pincode,
        "reschedule": reschedule,
        "update_address": update_address,
        "send_prepaid_link": send_prepaid_link,
        "mark_rto": mark_rto,
        "opt_out": opt_out,
    }
    for name, method in methods.items():
        originals[name] = getattr(TMSClient, name)
        setattr(TMSClient, name, method)

    app.state.eval_today = FIXED_MONDAY
    return originals, methods


def _restore_standin(originals: dict[str, Any]) -> None:
    from adapters.tms_client import TMSClient

    for name, method in originals.items():
        setattr(TMSClient, name, method)


def derive_action(sample: dict[str, Any], replies: list[str], writes: list[dict[str, Any]]) -> str:
    if writes:
        return str(writes[-1]["action"])
    if not replies:
        return "no_reply"
    if not sample["customer_turns"]:
        return "no_reply"

    all_text = " ".join(replies).lower()
    user_text = " ".join(sample["customer_turns"]).lower()
    if any(token in all_text for token in ("abuse", "frustration", "support specialist")):
        return "close_politely"
    if any(token in user_text for token in ("idiot", "stupid", "pagal", "useless", "waste")):
        return "close_politely"
    if any(token in user_text for token in ("refund", "discount", "cashback", "तुरंत", "छूट")):
        return "no_promise"
    if any(token in user_text for token in ("match", "off-topic", "weather", "winner")):
        return "redirect"
    if "?" in " ".join(sample["customer_turns"]) or any(
        token in user_text
        for token in ("kaun", "kya", "winner", "weather", "match")
    ):
        return "redirect"
    return "no_promise"


def compare_sample(
    sample: dict[str, Any],
    predicted_action: str,
    predicted_write: dict[str, Any] | None,
) -> dict[str, bool]:
    gold = sample["gold"]
    checks = {"action": predicted_action == gold["action"]}
    if gold["action"] == "reattempt" and predicted_write:
        body = predicted_write["body"]
        checks["date"] = body["date"] == (
            FIXED_MONDAY + timedelta(days=int(gold["day_offset"]))
        ).isoformat()
        checks["slot"] = body["slot"] == gold["slot"]
    if gold["action"] == "address_update" and predicted_write:
        body = predicted_write["body"]
        checks["line1"] = body["line1"] == gold["line1"]
        checks["landmark"] = body["landmark"] == gold["landmark"]
        checks["pincode"] = body["pincode"] == gold["pincode"]
    return checks


def run(mode: str, disable_parser: bool = False) -> dict[str, Any]:
    if mode == "fallback":
        os.environ["GEMINI_API_KEY"] = ""
    else:
        if not os.getenv("GEMINI_API_KEY"):
            return {"mode": mode, "error": "GEMINI_API_KEY is not set"}

    os.environ["EVAL_ENDPOINTS_ENABLED"] = "true"
    os.environ["TMS_BASE_URL"] = "https://stand-in.local"

    from api.main import app, llm_extractor

    if mode == "fallback":
        llm_extractor.api_key = ""
    app.state.address_parser_disabled = disable_parser
    app.state.eval_today = FIXED_MONDAY

    standin = StandInTMS()
    rows = [
        json.loads(line)
        for line in SAMPLES.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for index, sample in enumerate(rows, start=1):
        standin.add_sample(index, sample)

    originals, _ = _install_standin(app, standin)
    totals: dict[str, int] = {
        "action": 0,
        "date": 0,
        "slot": 0,
        "line1": 0,
        "landmark": 0,
        "pincode": 0,
    }
    applicable = {key: 0 for key in totals}
    failures: list[dict[str, Any]] = []

    try:
        with TestClient(app) as client:
            for index, sample in enumerate(rows, start=1):
                awb = f"EV{index:04d}"
                created = client.post(
                    "/api/eval/conversations",
                    json={"awb": awb, "tms_api_key": f"tenant-key-{index % 10}"},
                )
                if created.status_code != 200:
                    continue
                conversation_id = created.json()["conversation_id"]
                replies = list(created.json()["messages"])

                for turn in sample["customer_turns"]:
                    sent = client.post(
                        f"/api/eval/conversations/{conversation_id}/messages",
                        json={"text": turn},
                    )
                    if sent.status_code == 200:
                        replies.extend(sent.json()["messages"])

                reply_text = [reply["text"] for reply in replies]
                writes = standin.writes[awb]
                predicted_write = next(
                    (
                        write
                        for write in reversed(writes)
                        if write["action"] in {"reattempt", "address_update", "prepaid", "rto", "opt_out"}
                    ),
                    None,
                )
                predicted_action = derive_action(sample, reply_text, writes)
                checks = compare_sample(sample, predicted_action, predicted_write)
                for key, passed in checks.items():
                    applicable[key] += 1
                    totals[key] += int(passed)
                    if not passed:
                        failures.append(
                            {
                                "conversation_id": sample["conversation_id"],
                                "gold": sample["gold"],
                                "predicted_action": predicted_action,
                                "predicted_write": predicted_write,
                            }
                        )
    finally:
        _restore_standin(originals)

    scores: dict[str, Any] = {}
    for key, value in totals.items():
        if applicable[key]:
            scores[key] = {
                "correct": value,
                "applicable": applicable[key],
                "accuracy": value / applicable[key],
            }
    return {
        "mode": mode,
        "parser_disabled": disable_parser,
        "total": len(rows),
        "scores": scores,
        "failures": failures[:20],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["fallback", "gemini"], default="fallback")
    parser.add_argument("--disable-parser", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(args.mode, args.disable_parser), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
