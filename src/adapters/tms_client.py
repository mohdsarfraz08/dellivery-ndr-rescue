from __future__ import annotations

import asyncio
import hashlib
import json
import time
from typing import Any

import httpx


class TokenBucketRateLimiter:
    """Async token-bucket limiter shared across poller and write workers."""

    def __init__(self, rate_per_minute: int = 25, burst: int = 5) -> None:
        self.capacity = float(burst)
        self.tokens = float(burst)
        self.refill_rate = rate_per_minute / 60.0  # tokens per second
        self.last_refill = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                elapsed = now - self.last_refill
                self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_rate)
                self.last_refill = now

                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return

                wait_seconds = (1.0 - self.tokens) / self.refill_rate

            await asyncio.sleep(wait_seconds)


def build_idempotency_key(ndr_id: str, action: str, payload: dict[str, Any]) -> str:
    """Deterministic key so retries under HTTP 500s never double-write."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
    return f"{ndr_id}:{action}:{payload_hash}"


class TMSClient:
    """Rate-limited, idempotent async client for the legacy Dellivery TMS."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        rate_limiter: TokenBucketRateLimiter | None = None,
        max_retries: int = 3,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.base_url = self.base_url.removesuffix("/v1")
        self.api_key = api_key
        self.rate_limiter = rate_limiter or TokenBucketRateLimiter(rate_per_minute=25, burst=5)
        self.max_retries = max_retries
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout_seconds,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _request_with_retry(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        headers: dict[str, str] = {}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            await self.rate_limiter.acquire()
            try:
                resp = await self._client.request(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    headers=headers,
                )
                if resp.status_code in {429, 500, 502, 503, 504}:
                    raise httpx.HTTPStatusError(
                        f"Retryable TMS status {resp.status_code}",
                        request=resp.request,
                        response=resp,
                    )
                resp.raise_for_status()
                return resp.json() if resp.content else {}
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt == self.max_retries:
                    break
                backoff = min(2 ** (attempt - 1), 8)
                await asyncio.sleep(backoff)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status not in {429, 500, 502, 503, 504}:
                    raise RuntimeError(f"TMS returned HTTP {status}") from exc
                last_exc = exc
                if attempt == self.max_retries:
                    break
                retry_after = exc.response.headers.get("Retry-After")
                try:
                    backoff = float(retry_after) if retry_after else min(2 ** (attempt - 1), 8)
                except ValueError:
                    backoff = min(2 ** (attempt - 1), 8)
                await asyncio.sleep(backoff)

        raise RuntimeError(f"TMS {method} {path} failed after {self.max_retries} attempts") from last_exc

    async def fetch_ndr_page(self, page: int = 1, page_size: int = 50) -> dict[str, Any]:
        return await self._request_with_retry(
            "GET",
            "/v1/ndr",
            params={"status": "open", "page": page, "per_page": page_size},
        )

    async def fetch_ndr_by_awb(self, awb: str) -> dict[str, Any]:
        data = await self._request_with_retry(
            "GET",
            "/v1/ndr",
            params={"status": "open", "awb": awb, "page": 1, "per_page": 50},
        )
        items = data.get("data", data.get("items", []))
        if not items:
            raise RuntimeError(f"No open NDR found for AWB {awb}")
        return items[0]

    async def fetch_shipment(self, awb: str) -> dict[str, Any]:
        return await self._request_with_retry("GET", f"/v1/shipments/{awb}")

    async def check_pincode(self, pincode: str) -> dict[str, Any]:
        return await self._request_with_retry(
            "GET",
            f"/v1/pincodes/{pincode}",
        )

    async def reschedule(self, awb: str, delivery_date: str, slot: str) -> dict[str, Any]:
        payload = {"date": delivery_date, "slot": slot}
        key = build_idempotency_key(awb, "reschedule", payload)
        return await self._request_with_retry(
            "POST", f"/v1/shipments/{awb}/reattempt", json_body=payload, idempotency_key=key
        )

    async def update_address(
        self,
        awb: str,
        address: str,
        pincode: str,
        landmark: str = "",
        city: str = "Gurugram",
    ) -> dict[str, Any]:
        payload = {
            "line1": address,
            "landmark": landmark,
            "city": city or "Gurugram",
            "pincode": pincode,
        }
        key = build_idempotency_key(awb, "update_address", payload)
        return await self._request_with_retry(
            "POST", f"/v1/shipments/{awb}/address", json_body=payload, idempotency_key=key
        )

    async def send_prepaid_link(self, awb: str) -> dict[str, Any]:
        payload = {"mode": "prepaid"}
        key = build_idempotency_key(awb, "prepaid_link", payload)
        return await self._request_with_retry(
            "POST", f"/v1/shipments/{awb}/payment-mode", json_body=payload, idempotency_key=key
        )

    async def opt_out(self, awb: str) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        key = build_idempotency_key(awb, "opt_out", payload)
        return await self._request_with_retry(
            "POST", f"/v1/shipments/{awb}/opt-out", json_body=payload, idempotency_key=key
        )

    async def mark_rto(self, awb: str, reason: str = "Customer refused") -> dict[str, Any]:
        payload = {"reason": reason}
        key = build_idempotency_key(awb, "mark_rto", payload)
        return await self._request_with_retry(
            "POST", f"/v1/shipments/{awb}/rto", json_body=payload, idempotency_key=key
        )
