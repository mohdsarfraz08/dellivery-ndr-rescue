# Conversation State Machine

The LLM is strictly used for language detection and structured JSON intent/slot extraction. All state transitions, date validations, and TMS write calls are enforced deterministically in Python.

## States
* `INITIATED` — Poller ingested `(ndr_id, attempt_no)` and sent opening message.
* `AWAITING_INPUT` — Waiting for customer reply (max 1 reminder before escalation).
* `VALIDATING` — Code-level checks running (date window, Sunday ban, pincode check).
* `RESCUED` — Valid TMS write queued/completed.
* `RTO` — Confirmed refusal / non-order; marked for Return to Origin.
* `OPTED_OUT` — Customer sent `STOP` (or equivalent); all outbound blocked.
* `ESCALATED` — Handed off to the Gurugram NDR desk (silence, abuse, low confidence, out-of-scope).

## Flows by NDR Reason Code

| Reason Code | Bot Prompt Goal | Validation Rule | TMS Write Action | Exit State |
| :--- | :--- | :--- | :--- | :--- |
| `CUSTOMER_NOT_REACHABLE` | Confirm interest + get reachable date/slot | `today` to `+3 days`, no Sundays; `morning`/`afternoon`/`evening` | `reschedule` | `RESCUED` |
| `FUTURE_DELIVERY_REQUESTED` | Collect preferred date/slot | Same date/slot rules; reject Sundays or `> +3 days` | `reschedule` | `RESCUED` |
| `ADDRESS_ISSUE` | Collect house/flat no., landmark, pincode | Call TMS pincode check first; write only if serviceable | `pincode_check` → `update_address` | `RESCUED` |
| `COD_NOT_READY` | Offer reschedule or prepaid payment link | No unauthorized discounts or cashback offers | `send_prepaid_link` or `reschedule` | `RESCUED` |
| `CUSTOMER_REFUSED` | Ask reason once; if "never ordered", ask once about family | No arguing or guilt-tripping | `mark_rto` or `escalate` | `RTO` / `ESCALATED` |

## Global Rules
* **Language Lock:** Detect language from the customer's first reply (`en`, `hi` Devanagari, `hinglish` Roman, `ta`) and lock for the session.
* **No Reply:** Send exactly 1 reminder after timeout, then move to `ESCALATED`.
* **Abuse:** One polite closing message, log transcript, move to `ESCALATED`.
