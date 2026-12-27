# Discovery

## Users and current process

The prototype serves two primary users:

- **Customers** enter an AWB and use the `/chat` page to reschedule delivery, update an address, switch COD to prepaid, or opt out.
- **Gurugram operations agents** use the console to inspect cases, filter the inbox, review PII-redacted or original text, view shipment timelines, take over a conversation, and resume bot handling.

Today, a failed delivery is read from the TMS through the poller and is stored in SQLite. Deterministic rules and the optional Gemini intent extractor select the next state. A customer must confirm a write where required. Confirmed writes are queued and accepted by the TMS before the case is marked rescued.

## Metrics and scope

The console reports total cases, rescued cases, escalations, rescue rate, and average resolution time. Contacted and cost fields are available for reporting; the current measured cost per rescued shipment is shown as zero because the local prototype does not yet persist provider usage tokens. The operational targets remain:

- Rescue rate above 85% for eligible outcomes
- 100% opt-out and STOP handling
- One write per reschedule attempt
- No PII sent to the LLM

In scope: sandbox TMS reads and writes, four reply languages, confirmation-before-write, address and pincode handling, STOP handling, human takeover, eval endpoints, console login, and SQLite persistence.

Out of scope: real courier dispatch, payment processing, production identity providers, multi-brand configuration, voice calls, analytics warehousing, and a durable production database.

## Risks and mitigations

- **Dropped TMS responses:** database idempotency and shipment re-reading protect against duplicate writes.
- **Incorrect dates or slots:** deterministic date and Sunday rules validate extracted values.
- **PII exposure:** names, phones, emails, pincodes, and addresses are redacted before LLM calls.
- **LLM failure:** a rule-based intent reader provides a safe fallback.
- **Free-tier hosting:** Render may sleep and SQLite/demo data may reset on restart.
- **Ambiguous customer language:** the rule-based fallback can miss phrasings outside the supported patterns.
