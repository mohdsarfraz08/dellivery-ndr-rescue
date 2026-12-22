# Legal, Compliance & Brand Guardrails

## 1. Pre-LLM Opt-Out (`STOP`) Interceptor
* Runs deterministically before any LLM call (zero AI cost).
* Matches `STOP`, `unsubscribe`, `band karo`, and configured Hindi/Tamil opt-out keywords.
* Actions triggered immediately:
  1. Call TMS opt-out endpoint with `Idempotency-Key`.
  2. Set local `opt_outs` suppression flag.
  3. Send one confirmation message and block all future outbound messages.

## 2. PII Redaction Middleware
* Raw `customer.name`, `customer.phone`, and `address.line1` never leave our backend boundary for an external LLM.
* **Before LLM call:** `"Call Rahul at 9876543210, flat 402 MG Road"` → `"Call [NAME] at [PHONE], [ADDRESS]"`
* **After LLM call:** Re-hydrate opaque tokens locally only when writing to the TMS or rendering in the authenticated Gurugram NDR Desk Console.

## 3. Policy Output Filter (No Unauthorized Promises)
* Post-LLM validator blocks outgoing messages containing unauthorized offers:
  * Discounts / percentage-off promises to convert COD to prepaid.
  * Refunds or free-delivery guarantees.
* Any blocked draft falls back to a safe templated response or escalates to a human agent.

## 4. Scheduling Guardrails
* Enforced in code: delivery dates must fall within `[today, today + 3 days]`.
* Sundays are strictly blocked.
* Allowed slots only: `morning`, `afternoon`, `evening`.
