# System Architecture — Dellivery NDR Rescue

## Overview
Dellivery NDR Rescue decouples legacy TMS ingestion from real-time customer conversations so slow APIs, dropped webhooks, and HTTP 500s never block customer replies or cause double-booked courier runs.

## High-Level Data Flow

```text
[TMS NDR Feed (50/page)] ──(Poller + Token Bucket, ≤30 req/min)──► [PostgreSQL + Outbox Queue]
                                                                            │
                                                                            ▼
[Customer Chat] ◄──► [STOP & PII Guard] ◄──► [Deterministic State Machine] ◄──► [LLM Intent Extractor]
                                                                            │
                                                  (Idempotency-Key + Retry) ▼
                                                                   [TMS Write Endpoints]
                                                                   • Pincode Check
                                                                   • Reschedule / Update Address
                                                                   • Send Prepaid Link
                                                                   • Opt-Out (STOP)
                                                                            │
                                                                            ▼
                                                             [Gurugram NDR Desk Console]
