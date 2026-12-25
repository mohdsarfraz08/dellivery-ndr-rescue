# TMS Sandbox Contract Notes

Base URL: `https://d2fx6o52qv8n2b.cloudfront.net`

## Authentication

- Header: `Authorization: Bearer <tms_api_key>`
- Tenant creation: `POST /v1/sandbox/tenants`
- Body: `{"name": "tenant name"}`

## Reads

- Paginated NDR list: `GET /v1/ndr?status=open|closed&page=1&per_page=50`
- One NDR by AWB: `GET /v1/ndr?status=open&awb=<awb>&page=1&per_page=50`
- Shipment and timeline: `GET /v1/shipments/<awb>`
- Pincode serviceability: `GET /v1/pincodes/<pincode>`

## Writes

- Reattempt: `POST /v1/shipments/<awb>/reattempt`
- Body: `{"date": "YYYY-MM-DD", "slot": "morning|afternoon|evening", "note": "..."}`
- Address: `POST /v1/shipments/<awb>/address`
- Body: `{"line1": "...", "landmark": "...", "city": "...", "pincode": "..."}`
- Prepaid: `POST /v1/shipments/<awb>/payment-mode`
- Body: `{"mode": "prepaid"}`
- RTO: `POST /v1/shipments/<awb>/rto`
- Body: `{"reason": "..."}`
- Opt-out: `POST /v1/shipments/<awb>/opt-out`
- Body: `{}`

All writes accept `Idempotency-Key`. The sandbox rate limit is 30 requests per minute per key and may return 429 with `Retry-After`.
