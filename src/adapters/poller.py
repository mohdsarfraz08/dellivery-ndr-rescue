from __future__ import annotations

from collections.abc import Callable
from typing import Any

from adapters.tms_client import TMSClient


class NDRPoller:
    """Polls paginated TMS NDR feeds and deduplicates on (ndr_id, attempt_no)."""

    def __init__(
        self,
        tms_client: TMSClient,
        on_new_event: Callable[[dict[str, Any]], Any] | None = None,
        page_size: int = 50,
    ) -> None:
        self.tms_client = tms_client
        self.on_new_event = on_new_event
        self.page_size = page_size
        self._seen: set[tuple[str, int]] = set()

    async def poll_once(self) -> list[dict[str, Any]]:
        """Fetch all pages for one cycle and return only unseen NDR records."""
        page = 1
        fresh_events: list[dict[str, Any]] = []

        while True:
            data = await self.tms_client.fetch_ndr_page(page=page, page_size=self.page_size)
            items: list[dict[str, Any]] = data.get("items", [])
            if not items:
                break

            for event in items:
                key = (str(event["ndr_id"]), int(event.get("attempt_no", 1)))
                if key in self._seen:
                    continue
                self._seen.add(key)
                fresh_events.append(event)
                if self.on_new_event is not None:
                    self.on_new_event(event)

            if len(items) < self.page_size:
                break
            page += 1

        return fresh_events
