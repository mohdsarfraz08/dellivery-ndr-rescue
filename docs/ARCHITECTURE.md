# System Architecture — Dellivery NDR Rescue

## Overview
Dellivery NDR Rescue decouples legacy TMS ingestion from real-time customer conversations so slow APIs, dropped webhooks, and HTTP 500s never block customer replies or cause double-booked courier runs.

## High-Level Data Flow

```text
[TMS NDR Poller] --> [SQLite Cases + Outbox]
                              |
                              v
[Customer Chat] --> [STOP + PII Guard]
                              |
                              v
[Rule-Based Reader / Gemini] -> [Deterministic State Machine]
                              |
                              v
[Idempotent TMS Writes] --> [TMS Sandbox]
                              |
                              v
[Gurugram NDR Desk Console]
```

## Runtime Components

- **FastAPI:** serves console APIs, customer chat, eval APIs, and the built frontend.
- **SQLite:** persists cases, message history, opt-outs, seen NDR events, reservations, and outbox jobs.
- **TMS poller:** reads sandbox NDR events and upserts cases locally.
- **Outbox worker:** retries writes with idempotency and shipment re-reading.
- **PII redactor and policy guard:** redact customer data and block unsafe actions.
- **Deterministic state machine:** validates transitions, confirmations, address data, and final outcomes.

## Data Model

- `ndr_cases`: state, AWB, attempt, reason, language, customer fields, and takeover.
- `messages`: ordered customer, bot, and support-agent timeline.
- `opt_outs`: phone numbers that must bypass bot processing.
- `seen_ndr_events`: durable polling deduplication.
- `reschedule_slots`: unique `(tenant, NDR, attempt)` reservation.
- `outbox_jobs`: action, payload, status, retry state, and idempotency metadata.

## Trade-offs

SQLite keeps the prototype simple but is not suitable for concurrent multi-instance production writes. The TMS remains authoritative for write outcomes, and a case becomes rescued only after a successful write. Gemini is used only for intent extraction; the state machine decides actions and replies. Console authentication uses a shared password for the demo and is not a production identity provider.
