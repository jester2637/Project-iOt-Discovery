from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .models import DeviceRecord, Observation, utcnow


SCHEMA_VERSION = 13


def advance_schema_version(connection: sqlite3.Connection, target_version: int) -> int:
    """Advance schema metadata monotonically; never lower an existing version."""
    target = int(target_version)
    if target < 1:
        raise ValueError("Schema version must be a positive integer.")

    row = connection.execute(
        "SELECT value FROM schema_meta WHERE key='schema_version'"
    ).fetchone()
    current = 0
    if row is not None:
        raw = row[0]
        try:
            current = int(raw)
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                f"Invalid schema_version metadata: {raw!r}"
            ) from exc
        if current < 0:
            raise RuntimeError(
                f"Invalid schema_version metadata: {raw!r}"
            )

    effective = max(current, target)
    connection.execute(
        """
        INSERT INTO schema_meta(key, value) VALUES('schema_version', ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value
        """,
        (str(effective),),
    )
    return effective


class SQLiteStore:
    """Small durable store for device state and discovery evidence."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS devices (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    record_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    observation_json TEXT NOT NULL,
                    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
                );
                """
            )
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS identity_keys (
                    identity_key TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    PRIMARY KEY(identity_key, device_id),
                    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_observations_device_time
                    ON observations(device_id, observed_at DESC);
                CREATE INDEX IF NOT EXISTS idx_observations_source_time
                    ON observations(source, observed_at DESC);
                CREATE INDEX IF NOT EXISTS idx_observations_retention_time
                    ON observations(julianday(observed_at), id);
                CREATE INDEX IF NOT EXISTS idx_observations_device_id
                    ON observations(device_id, id DESC);
                CREATE TABLE IF NOT EXISTS observation_daily_summaries (
                    day TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    observation_count INTEGER NOT NULL,
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    PRIMARY KEY(day, device_id, source),
                    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_observation_summaries_device_day
                    ON observation_daily_summaries(device_id, day DESC);
                CREATE INDEX IF NOT EXISTS idx_identity_key
                    ON identity_keys(identity_key);
                CREATE TABLE IF NOT EXISTS control_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    adapter_id TEXT,
                    operation TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    detail_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_control_audit_time
                    ON control_audit(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_control_audit_device
                    ON control_audit(device_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS control_review_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reviewed_at TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    device_name TEXT NOT NULL,
                    adapter_id TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    decision TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
                    evidence_fingerprint TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    note TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_control_review_decision_key
                    ON control_review_decisions(device_id, adapter_id, operation, id DESC);
                CREATE INDEX IF NOT EXISTS idx_control_review_decision_time
                    ON control_review_decisions(reviewed_at DESC);
                CREATE TABLE IF NOT EXISTS inactive_control_profiles (
                    profile_id TEXT PRIMARY KEY,
                    proposal_id TEXT NOT NULL UNIQUE,
                    registered_at TEXT NOT NULL,
                    review_decision_id INTEGER NOT NULL,
                    evidence_fingerprint TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    device_name TEXT NOT NULL,
                    adapter_id TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    profile_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_inactive_control_profiles_device
                    ON inactive_control_profiles(device_id, adapter_id, operation);
                CREATE TABLE IF NOT EXISTS inactive_profile_activation_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reviewed_at TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    proposal_id TEXT NOT NULL,
                    decision TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
                    evidence_fingerprint TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    note TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_inactive_activation_decision_profile
                    ON inactive_profile_activation_decisions(profile_id, id DESC);
                CREATE INDEX IF NOT EXISTS idx_inactive_activation_decision_time
                    ON inactive_profile_activation_decisions(reviewed_at DESC);
                CREATE TABLE IF NOT EXISTS inert_promotion_records (
                    record_id TEXT PRIMARY KEY,
                    promotion_proposal_id TEXT NOT NULL UNIQUE,
                    recorded_at TEXT NOT NULL,
                    inactive_profile_id TEXT NOT NULL,
                    proposal_id TEXT NOT NULL,
                    activation_decision_id INTEGER NOT NULL,
                    activation_evidence_fingerprint TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    adapter_id TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    record_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_inert_promotion_record_device
                    ON inert_promotion_records(device_id, adapter_id, operation);
                CREATE TABLE IF NOT EXISTS dynamic_executable_profiles (
                    profile_id TEXT PRIMARY KEY,
                    registration_contract_id TEXT NOT NULL UNIQUE,
                    promotion_record_id TEXT NOT NULL UNIQUE,
                    registered_at TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    adapter_id TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    profile_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_dynamic_executable_profile_device
                    ON dynamic_executable_profiles(device_id, adapter_id, operation);
                CREATE TABLE IF NOT EXISTS dynamic_execution_link_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    action TEXT NOT NULL CHECK(action IN ('linked', 'unlinked')),
                    evidence_fingerprint TEXT NOT NULL,
                    event_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_dynamic_execution_link_profile
                    ON dynamic_execution_link_events(profile_id, id DESC);
                CREATE TABLE IF NOT EXISTS dynamic_physical_transition_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    action TEXT NOT NULL CHECK(action IN (
                        'transition_authorized', 'transition_authorization_revoked',
                        'quarantine_released', 'quarantine_restored'
                    )),
                    link_event_id INTEGER NOT NULL,
                    link_evidence_fingerprint TEXT NOT NULL,
                    evidence_fingerprint TEXT NOT NULL,
                    event_json TEXT NOT NULL,
                    FOREIGN KEY(link_event_id) REFERENCES dynamic_execution_link_events(id)
                );
                CREATE INDEX IF NOT EXISTS idx_dynamic_physical_transition_profile
                    ON dynamic_physical_transition_events(profile_id, id DESC);
                CREATE INDEX IF NOT EXISTS idx_dynamic_physical_transition_link
                    ON dynamic_physical_transition_events(link_event_id, id DESC);
                CREATE TABLE IF NOT EXISTS device_overrides (
                    device_id TEXT PRIMARY KEY,
                    name TEXT,
                    category TEXT,
                    device_type TEXT,
                    area TEXT,
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    note TEXT,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS live_state_fields (
                    device_id TEXT NOT NULL,
                    state_key TEXT NOT NULL,
                    source TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    stale_after_seconds REAL NOT NULL,
                    value_json TEXT NOT NULL,
                    PRIMARY KEY(device_id, state_key),
                    FOREIGN KEY(device_id) REFERENCES devices(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_live_state_source
                    ON live_state_fields(source);
                """
            )
            override_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(device_overrides)").fetchall()
            }
            if "area" not in override_columns:
                connection.execute("ALTER TABLE device_overrides ADD COLUMN area TEXT")
            advance_schema_version(connection, SCHEMA_VERSION)

    @staticmethod
    def _identity_rows(device: DeviceRecord) -> list[tuple[str, str]]:
        rows = [(f"mac:{value}", "mac") for value in device.mac_addresses]
        rows.extend((f"ble:{value}", "ble") for value in device.ble_addresses)
        rows.extend((f"service:{value}", "service") for value in device.service_ids)
        rows.extend((f"ip:{value}", "ip") for value in device.ip_addresses)
        return rows

    def load_devices(self) -> list[DeviceRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT record_json FROM devices ORDER BY created_at"
            ).fetchall()
        return [DeviceRecord.model_validate_json(row["record_json"]) for row in rows]

    def save_device_record(self, device: DeviceRecord) -> None:
        """Persist current device state without inventing a discovery observation."""
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO devices(id, created_at, last_seen, record_json)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    last_seen = excluded.last_seen,
                    record_json = excluded.record_json
                """,
                (device.id, device.created_at.isoformat(), device.last_seen.isoformat(), device.model_dump_json()),
            )

    def save_reconciled_ingest(
        self,
        device: DeviceRecord,
        observation: Observation,
        reconciled_devices: list[DeviceRecord],
    ) -> None:
        """Persist IP-owner corrections and their triggering observation atomically."""
        timestamp = observation.observed_at.isoformat()
        with self._connect() as connection:
            for reconciled in reconciled_devices:
                connection.execute(
                    """
                    INSERT INTO devices(id, created_at, last_seen, record_json)
                    VALUES(?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        last_seen = excluded.last_seen,
                        record_json = excluded.record_json
                    """,
                    (
                        reconciled.id,
                        reconciled.created_at.isoformat(),
                        reconciled.last_seen.isoformat(),
                        reconciled.model_dump_json(),
                    ),
                )
            connection.execute(
                """
                INSERT INTO devices(id, created_at, last_seen, record_json)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    last_seen = excluded.last_seen,
                    record_json = excluded.record_json
                """,
                (device.id, device.created_at.isoformat(), device.last_seen.isoformat(), device.model_dump_json()),
            )
            connection.execute(
                """
                INSERT INTO observations(device_id, source, observed_at, observation_json)
                VALUES(?, ?, ?, ?)
                """,
                (device.id, observation.source.value, timestamp, observation.model_dump_json()),
            )
            for identity_key, kind in self._identity_rows(device):
                connection.execute(
                    """
                    INSERT INTO identity_keys(identity_key, kind, device_id, first_seen, last_seen)
                    VALUES(?, ?, ?, ?, ?)
                    ON CONFLICT(identity_key, device_id) DO UPDATE SET
                        last_seen = excluded.last_seen
                    """,
                    (identity_key, kind, device.id, timestamp, timestamp),
                )

    def save_ingest(self, device: DeviceRecord, observation: Observation) -> None:
        timestamp = observation.observed_at.isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO devices(id, created_at, last_seen, record_json)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    last_seen = excluded.last_seen,
                    record_json = excluded.record_json
                """,
                (device.id, device.created_at.isoformat(), device.last_seen.isoformat(), device.model_dump_json()),
            )
            connection.execute(
                """
                INSERT INTO observations(device_id, source, observed_at, observation_json)
                VALUES(?, ?, ?, ?)
                """,
                (device.id, observation.source.value, timestamp, observation.model_dump_json()),
            )
            for identity_key, kind in self._identity_rows(device):
                connection.execute(
                    """
                    INSERT INTO identity_keys(identity_key, kind, device_id, first_seen, last_seen)
                    VALUES(?, ?, ?, ?, ?)
                    ON CONFLICT(identity_key, device_id) DO UPDATE SET
                        last_seen = excluded.last_seen
                    """,
                    (identity_key, kind, device.id, timestamp, timestamp),
                )

    def clear(self) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM observations")
            connection.execute("DELETE FROM identity_keys")
            connection.execute("DELETE FROM devices")

    def observation_count(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) AS count FROM observations").fetchone()
        return int(row["count"])

    def history(self, *, device_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 1000))
        with self._connect() as connection:
            if device_id is None:
                rows = connection.execute(
                    """
                    SELECT id, device_id, source, observed_at, observation_json
                    FROM observations ORDER BY id DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT id, device_id, source, observed_at, observation_json
                    FROM observations WHERE device_id = ? ORDER BY id DESC LIMIT ?
                    """,
                    (device_id, limit),
                ).fetchall()

        return [
            {
                "id": int(row["id"]),
                "device_id": row["device_id"],
                "source": row["source"],
                "observed_at": row["observed_at"],
                "observation": json.loads(row["observation_json"]),
            }
            for row in rows
        ]



    def save_control_audit(
        self,
        *,
        device_id: str,
        adapter_id: str | None,
        operation: str,
        outcome: str,
        detail: dict[str, Any] | None = None,
    ) -> int:
        created_at = utcnow().isoformat()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO control_audit(
                    created_at, device_id, adapter_id, operation, outcome, detail_json
                ) VALUES(?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    device_id,
                    adapter_id,
                    operation,
                    outcome,
                    json.dumps(detail or {}, sort_keys=True),
                ),
            )
            return int(cursor.lastrowid)

    def control_audit(self, *, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 1000))
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, created_at, device_id, adapter_id,
                       operation, outcome, detail_json
                FROM control_audit ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "created_at": row["created_at"],
                "device_id": row["device_id"],
                "adapter_id": row["adapter_id"],
                "operation": row["operation"],
                "outcome": row["outcome"],
                "detail": json.loads(row["detail_json"]),
            }
            for row in rows
        ]

    def save_control_review_decision(
        self,
        *,
        device_id: str,
        device_name: str,
        adapter_id: str,
        operation: str,
        decision: str,
        evidence_fingerprint: str,
        evidence: dict[str, Any],
        note: str | None = None,
    ) -> int:
        if decision not in {"approved", "rejected"}:
            raise ValueError(f"Unsupported control review decision: {decision}")
        reviewed_at = utcnow().isoformat()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO control_review_decisions(
                    reviewed_at, device_id, device_name, adapter_id, operation,
                    decision, evidence_fingerprint, evidence_json, note
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reviewed_at, device_id, device_name, adapter_id, operation,
                    decision, evidence_fingerprint,
                    json.dumps(evidence, sort_keys=True, separators=(",", ":")),
                    note,
                ),
            )
            return int(cursor.lastrowid)

    def control_review_decisions(
        self, *, latest_only: bool = True, limit: int = 100,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 5000))
        with self._connect() as connection:
            if latest_only:
                rows = connection.execute(
                    """
                    SELECT d.* FROM control_review_decisions AS d
                    WHERE d.id IN (
                        SELECT MAX(id) FROM control_review_decisions
                        GROUP BY device_id, adapter_id, operation
                    )
                    ORDER BY d.id DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM control_review_decisions ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "reviewed_at": row["reviewed_at"],
                "device_id": row["device_id"],
                "device_name": row["device_name"],
                "adapter_id": row["adapter_id"],
                "operation": row["operation"],
                "decision": row["decision"],
                "evidence_fingerprint": row["evidence_fingerprint"],
                "evidence": json.loads(row["evidence_json"]),
                "note": row["note"],
                "profile_registered": False,
                "control_authority_granted": False,
            }
            for row in rows
        ]

    def save_inactive_control_profile(self, profile: dict[str, Any]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO inactive_control_profiles(
                    profile_id, proposal_id, registered_at, review_decision_id,
                    evidence_fingerprint, device_id, device_name, adapter_id,
                    operation, profile_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    profile["profile_id"], profile["proposal_id"], profile["registered_at"],
                    int(profile["review_decision_id"]), profile["evidence_fingerprint"],
                    profile["device_id"], profile["device_name"], profile["adapter_id"],
                    profile["operation"], json.dumps(profile, sort_keys=True, separators=(",", ":")),
                ),
            )

    def inactive_control_profiles(self, *, limit: int = 1000) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 5000))
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT profile_json FROM inactive_control_profiles ORDER BY registered_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [json.loads(row["profile_json"]) for row in rows]

    def save_inactive_profile_activation_decision(
        self, *, profile_id: str, proposal_id: str, decision: str,
        evidence_fingerprint: str, evidence: dict[str, Any], note: str | None = None,
    ) -> int:
        if decision not in {"approved", "rejected"}:
            raise ValueError(f"Unsupported activation decision: {decision}")
        reviewed_at = utcnow().isoformat()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO inactive_profile_activation_decisions(
                    reviewed_at, profile_id, proposal_id, decision,
                    evidence_fingerprint, evidence_json, note
                ) VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reviewed_at, profile_id, proposal_id, decision, evidence_fingerprint,
                    json.dumps(evidence, sort_keys=True, separators=(",", ":")), note,
                ),
            )
            return int(cursor.lastrowid)

    def inactive_profile_activation_decisions(
        self, *, latest_only: bool = True, limit: int = 1000,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 5000))
        with self._connect() as connection:
            if latest_only:
                rows = connection.execute(
                    """
                    SELECT d.* FROM inactive_profile_activation_decisions AS d
                    WHERE d.id IN (
                        SELECT MAX(id) FROM inactive_profile_activation_decisions
                        GROUP BY profile_id
                    )
                    ORDER BY d.id DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM inactive_profile_activation_decisions ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            {
                "id": int(row["id"]), "reviewed_at": row["reviewed_at"],
                "profile_id": row["profile_id"], "proposal_id": row["proposal_id"],
                "decision": row["decision"],
                "evidence_fingerprint": row["evidence_fingerprint"],
                "evidence": json.loads(row["evidence_json"]), "note": row["note"],
                "activation_performed": False, "promotion_performed": False,
                "control_authority_granted": False,
            }
            for row in rows
        ]

    def save_inert_promotion_record(self, record: dict[str, Any]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO inert_promotion_records(
                    record_id, promotion_proposal_id, recorded_at, inactive_profile_id,
                    proposal_id, activation_decision_id, activation_evidence_fingerprint,
                    device_id, adapter_id, operation, record_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["record_id"], record["promotion_proposal_id"], record["recorded_at"],
                    record["inactive_profile_id"], record["proposal_id"],
                    int(record["activation_decision_id"]), record["activation_evidence_fingerprint"],
                    record["device_id"], record["adapter_id"], record["operation"],
                    json.dumps(record, sort_keys=True, separators=(",", ":")),
                ),
            )

    def inert_promotion_records(self, *, limit: int = 1000) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 5000))
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT record_json FROM inert_promotion_records ORDER BY recorded_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [json.loads(row["record_json"]) for row in rows]

    def save_dynamic_executable_profile(self, record: dict[str, Any]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO dynamic_executable_profiles(
                    profile_id, registration_contract_id, promotion_record_id, registered_at,
                    device_id, adapter_id, operation, profile_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["profile_id"], record["registration_contract_id"],
                    record["promotion_record_id"], record["registered_at"],
                    record["profile"]["device_id"], record["profile"]["adapter_id"],
                    record["profile"]["operation"],
                    json.dumps(record, sort_keys=True, separators=(",", ":")),
                ),
            )

    def dynamic_executable_profiles(self, *, limit: int = 1000) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 5000))
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT profile_json FROM dynamic_executable_profiles ORDER BY registered_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [json.loads(row["profile_json"]) for row in rows]

    def save_dynamic_execution_link_event(self, event: dict[str, Any]) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO dynamic_execution_link_events(
                    recorded_at, profile_id, action, evidence_fingerprint, event_json
                ) VALUES(?, ?, ?, ?, ?)
                """,
                (
                    event["recorded_at"], event["profile_id"], event["action"],
                    event["evidence_fingerprint"],
                    json.dumps(event, sort_keys=True, separators=(",", ":")),
                ),
            )
            return int(cursor.lastrowid)

    def dynamic_execution_link_events(
        self, *, latest_only: bool = False, limit: int = 1000,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 5000))
        with self._connect() as connection:
            if latest_only:
                rows = connection.execute(
                    """
                    SELECT e.id, e.event_json
                    FROM dynamic_execution_link_events e
                    JOIN (
                        SELECT profile_id, MAX(id) AS max_id
                        FROM dynamic_execution_link_events GROUP BY profile_id
                    ) latest ON latest.max_id = e.id
                    ORDER BY e.id DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT id, event_json FROM dynamic_execution_link_events ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        rendered = []
        for row in rows:
            item = json.loads(row["event_json"])
            item["event_id"] = int(row["id"])
            rendered.append(item)
        return rendered

    def dynamic_execution_link_event(self, event_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, event_json FROM dynamic_execution_link_events WHERE id = ?",
                (int(event_id),),
            ).fetchone()
        if row is None:
            return None
        item = json.loads(row["event_json"])
        item["event_id"] = int(row["id"])
        return item

    def save_dynamic_physical_transition_event(self, event: dict[str, Any]) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO dynamic_physical_transition_events(
                    recorded_at, profile_id, action, link_event_id,
                    link_evidence_fingerprint, evidence_fingerprint, event_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["recorded_at"], event["profile_id"], event["action"],
                    int(event["link_event_id"]), event["link_evidence_fingerprint"],
                    event["evidence_fingerprint"],
                    json.dumps(event, sort_keys=True, separators=(",", ":")),
                ),
            )
            return int(cursor.lastrowid)

    def dynamic_physical_transition_events(
        self, *, latest_only: bool = False, limit: int = 1000,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 5000))
        with self._connect() as connection:
            if latest_only:
                rows = connection.execute(
                    """
                    SELECT e.id, e.event_json
                    FROM dynamic_physical_transition_events e
                    JOIN (
                        SELECT profile_id, MAX(id) AS max_id
                        FROM dynamic_physical_transition_events GROUP BY profile_id
                    ) latest ON latest.max_id = e.id
                    ORDER BY e.id DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT id, event_json FROM dynamic_physical_transition_events ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        rendered = []
        for row in rows:
            item = json.loads(row["event_json"])
            item["event_id"] = int(row["id"])
            rendered.append(item)
        return rendered

    def save_live_state_fields(
        self,
        device_id: str,
        source: str,
        values: dict[str, Any],
        *,
        observed_at: str,
        stale_after_seconds: float,
        replace_source: bool = True,
    ) -> None:
        with self._connect() as connection:
            if replace_source:
                connection.execute(
                    "DELETE FROM live_state_fields WHERE device_id = ? AND source = ?",
                    (device_id, source),
                )
            for state_key, value in values.items():
                connection.execute(
                    """
                    INSERT INTO live_state_fields(
                        device_id, state_key, source, observed_at,
                        stale_after_seconds, value_json
                    ) VALUES(?, ?, ?, ?, ?, ?)
                    ON CONFLICT(device_id, state_key) DO UPDATE SET
                        source=excluded.source,
                        observed_at=excluded.observed_at,
                        stale_after_seconds=excluded.stale_after_seconds,
                        value_json=excluded.value_json
                    """,
                    (
                        device_id, state_key, source, observed_at,
                        float(stale_after_seconds), json.dumps(value, sort_keys=True),
                    ),
                )

    def load_live_state_fields(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT device_id, state_key, source, observed_at,
                       stale_after_seconds, value_json
                FROM live_state_fields ORDER BY device_id, state_key
                """
            ).fetchall()
        return [
            {
                "device_id": row["device_id"],
                "state_key": row["state_key"],
                "source": row["source"],
                "observed_at": row["observed_at"],
                "stale_after_seconds": float(row["stale_after_seconds"]),
                "value": json.loads(row["value_json"]),
            }
            for row in rows
        ]

    def clear_live_state(self, device_id: str | None = None) -> None:
        with self._connect() as connection:
            if device_id is None:
                connection.execute("DELETE FROM live_state_fields")
            else:
                connection.execute(
                    "DELETE FROM live_state_fields WHERE device_id = ?",
                    (device_id,),
                )

    def save_device_override(
        self,
        device_id: str,
        *,
        name: str | None = None,
        category: str | None = None,
        device_type: str | None = None,
        area: str | None = None,
        capabilities: set[str] | None = None,
        note: str | None = None,
    ) -> None:
        updated_at = utcnow().isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO device_overrides(
                    device_id, name, category, device_type, area,
                    capabilities_json, note, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id) DO UPDATE SET
                    name=excluded.name,
                    category=excluded.category,
                    device_type=excluded.device_type,
                    area=excluded.area,
                    capabilities_json=excluded.capabilities_json,
                    note=excluded.note,
                    updated_at=excluded.updated_at
                """,
                (device_id, name, category, device_type, area,
                 json.dumps(sorted(capabilities or set())), note, updated_at),
            )

    def load_device_override(self, device_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT device_id, name, category, device_type, area,
                       capabilities_json, note, updated_at
                FROM device_overrides WHERE device_id = ?
                """,
                (device_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "device_id": row["device_id"],
            "name": row["name"],
            "category": row["category"],
            "device_type": row["device_type"],
            "area": row["area"],
            "capabilities": set(json.loads(row["capabilities_json"])),
            "note": row["note"],
            "updated_at": row["updated_at"],
        }

    def device_overrides(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT device_id FROM device_overrides ORDER BY updated_at DESC"
            ).fetchall()
        return [self.load_device_override(row["device_id"]) for row in rows]
