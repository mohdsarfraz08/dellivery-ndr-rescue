# Cost Analysis — ₹10 / Rescued Shipment Ceiling

## Goal
Keep total variable AI + messaging cost **≤ ₹10.00 per rescued shipment**.

## Design Levers Keeping Costs Low
1. **Pre-LLM Intercepts (₹0 AI cost):** `STOP` opt-outs and simple keyword confirmations never hit the LLM.
2. **State Machine Over Free-Form Chat:** Short, structured JSON extraction prompts keep input/output token counts minimal compared to open-ended multi-turn chat.
3. **1-Reminder Cap:** Prevents infinite retry loops on unresponsive customers.

## Tracking Formula (To Be Finalized After Replay Test)
```text
Cost per Rescued Shipment = (Total LLM Token Cost + Total Messaging Cost) / Total Rescued Shipments
```