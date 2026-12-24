from __future__ import annotations

import json
import urllib.error
import urllib.request

API_URL = "http://127.0.0.1:8000/webhook/chat"

DEMO_CASES = [
    {
        "ndr_id": "NDR-GUR-101",
        "attempt_no": 1,
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "customer_name": "Rahul Sharma",
        "customer_phone": "9876543210",
        "address_line1": "Flat 402, MG Road, Gurugram",
        "message": "Please deliver tomorrow morning, I was in a meeting.",
    },
    {
        "ndr_id": "NDR-GUR-102",
        "attempt_no": 2,
        "reason_code": "ADDRESS_ISSUE",
        "customer_name": "Priya Verma",
        "customer_phone": "9811223344",
        "address_line1": "Sector 45, Gurugram",
        "message": "House 18B, near Arya Samaj Mandir, pincode 122003",
    },
    {
        "ndr_id": "NDR-GUR-103",
        "attempt_no": 1,
        "reason_code": "CUSTOMER_REFUSED",
        "customer_name": "Amit Kumar",
        "customer_phone": "9900112233",
        "address_line1": "DLF Phase 3, Block U",
        "message": "I never ordered this parcel, cancel it.",
    },
    {
        "ndr_id": "NDR-GUR-104",
        "attempt_no": 2,
        "reason_code": "FUTURE_DELIVERY_REQUESTED",
        "customer_name": "Neha Singh",
        "customer_phone": "9717001122",
        "address_line1": "Sohna Road, Tower B",
        "message": "Out of station, deliver on 2026-12-26 afternoon please.",
    },
    {
        "ndr_id": "NDR-GUR-105",
        "attempt_no": 1,
        "reason_code": "COD_NOT_READY",
        "customer_name": "Vikram Mehta",
        "customer_phone": "9899887766",
        "address_line1": "Cyberhub Building 9",
        "message": "STOP",
    },
]


def seed() -> None:
    for payload in DEMO_CASES:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            API_URL,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                print(f"[OK] {payload['ndr_id']} -> state={body.get('state')}")
        except urllib.error.HTTPError as exc:
            print(f"[HTTP {exc.code}] {payload['ndr_id']} -> {exc.read().decode('utf-8', errors='ignore')}")
        except urllib.error.URLError as exc:
            print(f"[ERROR] Cannot reach {API_URL}: {exc.reason}")
            break


if __name__ == "__main__":
    seed()
