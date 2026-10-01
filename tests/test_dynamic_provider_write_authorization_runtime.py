from __future__ import annotations

import sqlite3

import pytest

from iot_discovery.dynamic_activation_runtime import ensure_dynamic_activation_schema
from iot_discovery.dynamic_authority_runtime import ensure_dynamic_authority_schema
from iot_discovery.dynamic_execution_admission_runtime import (
    ensure_dynamic_execution_admission_schema,
)
from iot_discovery.dynamic_grant_bridge_runtime import ensure_dynamic_grant_bridge_schema
from iot_discovery.dynamic_provider_write_authorization_runtime import (
    DYNAMIC_PROVIDER_WRITE_AUTHORIZATION_SCHEMA_VERSION,
    dynamic_provider_write_authorization_event,
    dynamic_provider_write_authorization_events,
    ensure_dynamic_provider_write_authorization_schema,
    save_dynamic_provider_write_authorization_event,
)
from iot_discovery.dynamic_quarantine_handoff_runtime import (
    ensure_dynamic_quarantine_handoff_schema,
)
from iot_discovery.dynamic_scoped_grant_runtime import ensure_dynamic_scoped_grant_schema
from iot_discovery.dynamic_scoped_session_runtime import ensure_dynamic_scoped_session_schema
from iot_discovery.persistence import SQLiteStore


def _schema_version(path) -> str:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _migrate_to_v20(path) -> None:
    ensure_dynamic_activation_schema(path)
    ensure_dynamic_authority_schema(path)
    ensure_dynamic_grant_bridge_schema(path)
    ensure_dynamic_quarantine_handoff_schema(path)
    ensure_dynamic_scoped_session_schema(path)
    ensure_dynamic_scoped_grant_schema(path)
    ensure_dynamic_execution_admission_schema(path)


def _fake_event() -> dict:
    return {
        "recorded_at": "2026-10-01T14:00:00+00:00",
        "profile_id": "dynamic-test",
        "action": "provider_authorization_prepared",
        "execution_admission_event_id": 999,
        "execution_admission_evidence_fingerprint": "admission-evidence",
        "scoped_grant_event_id": 998,
        "scoped_session_event_id": 997,
        "handoff_event_id": 996,
        "grant_bridge_event_id": 995,
        "authority_eligibility_event_id": 994,
        "registration_evidence_fingerprint": "registration-evidence",
        "activation_event_id": 993,
        "link_event_id": 992,
        "transition_event_id": 991,
        "session_fingerprint": "session-fingerprint",
        "device_id": "device-1",
        "adapter_id": "kasa-local",
        "operation": "power.set",
        "parameters": {"on": False},
        "intent_digest": "intent-evidence",
        "authorization_fingerprint": "authorization-evidence",
        "evidence_fingerprint": "provider-auth-evidence",
        "authorization_prepared": True,
        "historical_receipt_only": True,
        "generic_control_policy_reuse_allowed": False,
        "legacy_control_authorization_accepted": False,
        "dedicated_dynamic_authorization_required": True,
        "provider_gate_bypass_allowed": False,
        "provider_write_allowed": False,
        "execution_supported": False,
        "execution_authority_available": False,
        "control_authority_granted": False,
        "provider_write_performed": False,
        "device_mutation_performed": False,
    }


def test_v20_to_v21_migration_is_additive_and_healthy(tmp_path) -> None:
    path = tmp_path / "iot.db"
    SQLiteStore(path)
    _migrate_to_v20(path)
    assert _schema_version(path) == "20"

    ensure_dynamic_provider_write_authorization_schema(path)
    assert _schema_version(path) == str(DYNAMIC_PROVIDER_WRITE_AUTHORIZATION_SCHEMA_VERSION)

    with sqlite3.connect(path) as connection:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='dynamic_provider_write_authorization_events'"
        ).fetchone()
        count = connection.execute(
            "SELECT COUNT(*) FROM dynamic_provider_write_authorization_events"
        ).fetchone()
        quick = connection.execute("PRAGMA quick_check").fetchone()
        fk = connection.execute("PRAGMA foreign_key_check").fetchall()

    assert table == ("dynamic_provider_write_authorization_events",)
    assert count == (0,)
    assert quick == ("ok",)
    assert fk == []


def test_provider_write_authorization_empty_ledger_round_trips(tmp_path) -> None:
    path = tmp_path / "iot.db"
    SQLiteStore(path)
    _migrate_to_v20(path)
    ensure_dynamic_provider_write_authorization_schema(path)

    assert dynamic_provider_write_authorization_events(path, latest_only=False) == []
    assert dynamic_provider_write_authorization_events(path, latest_only=True) == []
    assert dynamic_provider_write_authorization_event(path, 999999) is None


def test_provider_write_authorization_foreign_keys_fail_closed(tmp_path) -> None:
    path = tmp_path / "iot.db"
    SQLiteStore(path)
    _migrate_to_v20(path)
    ensure_dynamic_provider_write_authorization_schema(path)

    with pytest.raises(sqlite3.IntegrityError):
        save_dynamic_provider_write_authorization_event(path, _fake_event())
