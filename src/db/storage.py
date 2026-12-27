from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any


class Storage:
    """Lightweight SQLite persistence for NDR cases, messages, opt-outs, and outbox jobs."""

    def __init__(self, db_path: str = "ndr_rescue.db") -> None:
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ndr_cases (
                    ndr_id TEXT PRIMARY KEY,
                    awb TEXT,
                    attempt_no INTEGER NOT NULL DEFAULT 1,
                    reason_code TEXT NOT NULL,
                    state TEXT NOT NULL,
                    language TEXT,
                    customer_name TEXT,
                    customer_phone TEXT,
                    address_line1 TEXT,
                    human_takeover INTEGER NOT NULL DEFAULT 0,
                    reminder_sent INTEGER NOT NULL DEFAULT 0,
                    never_ordered_asked INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ndr_id TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    sanitized_text TEXT NOT NULL,
                    display_text TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (ndr_id) REFERENCES ndr_cases(ndr_id)
                );

                CREATE TABLE IF NOT EXISTS opt_outs (
                    phone TEXT PRIMARY KEY,
                    ndr_id TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS outbox_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ndr_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    next_retry_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS seen_ndr_events (
                    ndr_id TEXT NOT NULL,
                    attempt_no INTEGER NOT NULL,
                    seen_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (ndr_id, attempt_no)
                );

                CREATE TABLE IF NOT EXISTS reschedule_slots (
                    tenant_id TEXT NOT NULL DEFAULT '',
                    ndr_id TEXT NOT NULL,
                    attempt_no INTEGER NOT NULL,
                    awb TEXT,
                    reserved_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (tenant_id, ndr_id, attempt_no)
                );
                """
            )
            existing_outbox_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(outbox_jobs)").fetchall()
            }
            if "idempotency_key" not in existing_outbox_columns:
                conn.execute("ALTER TABLE outbox_jobs ADD COLUMN idempotency_key TEXT")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_reschedule_attempt "
                "ON outbox_jobs(ndr_id, action, idempotency_key) "
                "WHERE action = 'reschedule'"
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_reschedule_ndr_attempt "
                "ON outbox_jobs(ndr_id, action, json_extract(payload_json, '$.attempt_no')) "
                "WHERE action = 'reschedule'"
            )
            existing_case_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(ndr_cases)").fetchall()
            }
            if "awb" not in existing_case_columns:
                conn.execute("ALTER TABLE ndr_cases ADD COLUMN awb TEXT")
            if "pending_action_json" not in existing_case_columns:
                conn.execute("ALTER TABLE ndr_cases ADD COLUMN pending_action_json TEXT")
            existing_slot_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(reschedule_slots)").fetchall()
            }
            if "tenant_id" not in existing_slot_columns:
                conn.execute("ALTER TABLE reschedule_slots RENAME TO reschedule_slots_old")
                conn.execute(
                    """
                    CREATE TABLE reschedule_slots (
                        tenant_id TEXT NOT NULL DEFAULT '',
                        ndr_id TEXT NOT NULL,
                        attempt_no INTEGER NOT NULL,
                        awb TEXT,
                        reserved_at TEXT DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (tenant_id, ndr_id, attempt_no)
                    )
                    """
                )
                conn.execute(
                    "INSERT OR IGNORE INTO reschedule_slots "
                    "(tenant_id, ndr_id, attempt_no, awb, reserved_at) "
                    "SELECT '', ndr_id, attempt_no, awb, reserved_at "
                    "FROM reschedule_slots_old"
                )
                conn.execute("DROP TABLE reschedule_slots_old")

    def upsert_case(
        self,
        *,
        ndr_id: str,
        attempt_no: int = 1,
        reason_code: str,
        state: str = "INITIATED",
        language: str | None = None,
        customer_name: str | None = None,
        customer_phone: str | None = None,
        address_line1: str | None = None,
        awb: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ndr_cases (
                    ndr_id, attempt_no, reason_code, state, language,
                    customer_name, customer_phone, address_line1, awb
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ndr_id) DO UPDATE SET
                    attempt_no = excluded.attempt_no,
                    state = excluded.state,
                    language = COALESCE(excluded.language, ndr_cases.language),
                    awb = COALESCE(excluded.awb, ndr_cases.awb),
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    ndr_id,
                    attempt_no,
                    reason_code,
                    state,
                    language,
                    customer_name,
                    customer_phone,
                    address_line1,
                    awb,
                ),
            )

    def get_case(self, ndr_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM ndr_cases WHERE ndr_id = ?", (ndr_id,)).fetchone()
            return dict(row) if row else None

    def list_cases(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ndr_cases ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def update_case_state(
        self,
        ndr_id: str,
        state: str,
        *,
        language: str | None = None,
        reminder_sent: bool | None = None,
        never_ordered_asked: bool | None = None,
        pending_action: dict[str, Any] | None = None,
        clear_pending_action: bool = False,
    ) -> None:
        fields = ["state = ?", "updated_at = CURRENT_TIMESTAMP"]
        params: list[Any] = [state]
        if language is not None:
            fields.append("language = ?")
            params.append(language)
        if reminder_sent is not None:
            fields.append("reminder_sent = ?")
            params.append(int(reminder_sent))
        if never_ordered_asked is not None:
            fields.append("never_ordered_asked = ?")
            params.append(int(never_ordered_asked))
        if pending_action is not None:
            fields.append("pending_action_json = ?")
            params.append(json.dumps(pending_action))
        elif clear_pending_action:
            fields.append("pending_action_json = NULL")
        params.append(ndr_id)

        with self._connect() as conn:
            conn.execute(f"UPDATE ndr_cases SET {', '.join(fields)} WHERE ndr_id = ?", params)

    def set_human_takeover(self, ndr_id: str, active: bool) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE ndr_cases SET human_takeover = ?, updated_at = CURRENT_TIMESTAMP WHERE ndr_id = ?",
                (int(active), ndr_id),
            )

    def add_message(self, ndr_id: str, sender: str, sanitized_text: str, display_text: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO messages (ndr_id, sender, sanitized_text, display_text) VALUES (?, ?, ?, ?)",
                (ndr_id, sender, sanitized_text, display_text),
            )

    def get_messages(self, ndr_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE ndr_id = ? ORDER BY id ASC", (ndr_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def record_opt_out(self, phone: str, ndr_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO opt_outs (phone, ndr_id) VALUES (?, ?)", (phone, ndr_id)
            )

    def is_ndr_event_seen(self, ndr_id: str, attempt_no: int) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM seen_ndr_events WHERE ndr_id = ? AND attempt_no = ?",
                (ndr_id, attempt_no),
            ).fetchone()
            return row is not None

    def mark_ndr_event_seen(self, ndr_id: str, attempt_no: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO seen_ndr_events (ndr_id, attempt_no) VALUES (?, ?)",
                (ndr_id, attempt_no),
            )

    def is_phone_opted_out(self, phone: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM opt_outs WHERE phone = ?", (phone,)).fetchone()
            return row is not None

    def reserve_reschedule_slot(
        self,
        ndr_id: str,
        attempt_no: int,
        awb: str | None = None,
        tenant_id: str = "",
    ) -> bool:
        with self._connect() as conn:
            try:
                conn.execute(
                    "INSERT INTO reschedule_slots "
                    "(tenant_id, ndr_id, attempt_no, awb) VALUES (?, ?, ?, ?)",
                    (tenant_id, ndr_id, attempt_no, awb),
                )
                return True
            except sqlite3.IntegrityError:
                return False

    def release_reschedule_slot(
        self,
        ndr_id: str,
        attempt_no: int,
        tenant_id: str = "",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM reschedule_slots "
                "WHERE tenant_id = ? AND ndr_id = ? AND attempt_no = ?",
                (tenant_id, ndr_id, attempt_no),
            )

    def enqueue_job(self, ndr_id: str, action: str, payload: dict[str, Any]) -> int:
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
        idempotency_key = f"{ndr_id}:{action}:{payload_hash}"
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM outbox_jobs WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if existing:
                return int(existing["id"])
            cur = conn.execute(
                "INSERT INTO outbox_jobs "
                "(ndr_id, action, payload_json, idempotency_key) VALUES (?, ?, ?, ?)",
                (ndr_id, action, json.dumps(payload), idempotency_key),
            )
            return int(cur.lastrowid)

    def fetch_due_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM outbox_jobs
                WHERE status = 'PENDING' AND datetime(next_retry_at) <= datetime('now')
                ORDER BY id ASC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_job_done(self, job_id: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE outbox_jobs SET status = 'DONE' WHERE id = ?", (job_id,))

    def mark_case_outcome(self, ndr_id: str, action: str) -> None:
        state = "RESCUED"
        if action == "mark_rto":
            state = "RTO"
        elif action == "opt_out":
            state = "OPTED_OUT"
        with self._connect() as conn:
            conn.execute(
                "UPDATE ndr_cases SET state = ?, updated_at = CURRENT_TIMESTAMP WHERE ndr_id = ?",
                (state, ndr_id),
            )

    def mark_job_retry(self, job_id: int, attempts: int, error: str, max_attempts: int = 5) -> None:
        status = "FAILED" if attempts >= max_attempts else "PENDING"
        delay_seconds = min(2**attempts, 60)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE outbox_jobs
                SET status = ?,
                    attempts = ?,
                    last_error = ?,
                    next_retry_at = datetime('now', '+' || ? || ' seconds')
                WHERE id = ?
                """,
                (status, attempts, error[:500], delay_seconds, job_id),
            )

    def get_kpis(self) -> dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT state, COUNT(*) AS cnt FROM ndr_cases GROUP BY state"
            ).fetchall()
            counts = {r["state"]: r["cnt"] for r in rows}
            total = sum(counts.values())
            rescued = counts.get("RESCUED", 0)
            resolved_row = conn.execute(
                """
                SELECT AVG(
                    (julianday(updated_at) - julianday(created_at)) * 1440
                ) AS avg_minutes
                FROM ndr_cases
                WHERE state IN ('RESCUED', 'RTO', 'OPTED_OUT', 'ESCALATED')
                """
            ).fetchone()
            avg_resolve_minutes = round(float(resolved_row["avg_minutes"] or 0), 1)
            return {
                "total_cases": total,
                "rescued": rescued,
                "rto": counts.get("RTO", 0),
                "opted_out": counts.get("OPTED_OUT", 0),
                "escalated": counts.get("ESCALATED", 0),
                "in_progress": counts.get("INITIATED", 0)
                + counts.get("AWAITING_INPUT", 0)
                + counts.get("VALIDATING", 0),
                "rescue_rate_pct": round((rescued / total) * 100, 1) if total else 0.0,
                "contacted": total,
                "avg_resolve_minutes": avg_resolve_minutes,
                "cost_per_rescued_inr": 0.0,
            }
