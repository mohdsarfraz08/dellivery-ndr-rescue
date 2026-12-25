from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from adapters.tms_client import TMSClient
from db.storage import Storage

logger = logging.getLogger(__name__)


class OutboxWorker:
    """Drains durable outbox jobs through the rate-limited, idempotent TMS client."""

    def __init__(
        self,
        storage: Storage,
        tms_client: TMSClient,
        *,
        max_attempts: int = 5,
        poll_interval: float = 2.0,
    ) -> None:
        self.storage = storage
        self.tms_client = tms_client
        self.max_attempts = max_attempts
        self.poll_interval = poll_interval
        self._stop_event = asyncio.Event()

    async def process_once(self) -> int:
        """Process all currently due jobs once. Returns number of jobs succeeded."""
        jobs = self.storage.fetch_due_jobs()
        succeeded = 0

        for job in jobs:
            job_id = int(job["id"])
            action = str(job["action"])
            ndr_id = str(job["ndr_id"])
            attempts = int(job["attempts"]) + 1
            payload: dict[str, Any] = json.loads(job["payload_json"])

            try:
                if action == "reschedule":
                    storage_reserved = self.storage.reserve_reschedule_slot(
                        ndr_id,
                        int(payload.get("attempt_no", 1)),
                        str(payload.get("awb") or ""),
                    )
                    if not storage_reserved:
                        logger.info(
                            "Reschedule slot already reserved for %s attempt %s",
                            ndr_id,
                            payload.get("attempt_no", 1),
                        )
                await self._dispatch(action, ndr_id, payload)
                self.storage.mark_job_done(job_id)
                self.storage.mark_case_outcome(ndr_id, action)
                succeeded += 1
            except (RuntimeError, ValueError, KeyError, OSError) as exc:
                logger.warning("Outbox job %s (%s) failed on attempt %s: %s", job_id, action, attempts, exc)
                self.storage.mark_job_retry(job_id, attempts, str(exc), max_attempts=self.max_attempts)

        return succeeded

    async def _dispatch(self, action: str, ndr_id: str, payload: dict[str, Any]) -> None:
        case = self.storage.get_case(ndr_id)
        awb = str(payload.get("awb") or (case or {}).get("awb") or "")
        if not awb:
            raise RuntimeError(f"No AWB available for TMS action {action}")
        if action == "reschedule":
            await self.tms_client.reschedule(
                awb,
                str(payload["delivery_date"]),
                str(payload["slot"]),
            )
        elif action == "update_address":
            await self.tms_client.update_address(
                awb,
                str(payload["address"]),
                str(payload["pincode"]),
                landmark=str(payload.get("landmark", "")),
                city=str(payload.get("city", "Gurugram")),
            )
        elif action == "send_prepaid_link":
            await self.tms_client.send_prepaid_link(awb)
        elif action == "opt_out":
            await self.tms_client.opt_out(awb)
        elif action == "mark_rto":
            await self.tms_client.mark_rto(awb)
        else:
            raise ValueError(f"Unsupported outbox action: {action}")

    async def run_forever(self) -> None:
        while not self._stop_event.is_set():
            await self.process_once()
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_interval)
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stop_event.set()
