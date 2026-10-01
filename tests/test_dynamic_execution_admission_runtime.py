from __future__ import annotations

import json
import sqlite3

import pytest

from iot_discovery.dynamic_activation_runtime import (
    ensure_dynamic_activation_schema,
    save_dynamic_activation_event,
)
from iot_discovery.dynamic_authority_runtime import (
    ensure_dynamic_authority_schema,
    save_dynamic_authority_eligibility_event,
)
from iot_discovery.dynamic_execution_admission_runtime import (
    DYNAMIC_EXECUTION_ADMISSION_SCHEMA_VERSION,
    dynamic_execution_admission_event,
    dynamic_execution_admission_events,
    ensure_dynamic_execution_admission_schema,
    save_dynamic_execution_admission_event,
)
from iot_discovery.dynamic_grant_bridge_runtime import (
    ensure_dynamic_grant_bridge_schema,
    save_dynamic_grant_bridge_event,
)
from iot_discovery.dynamic_quarantine_handoff_runtime import (
    ensure_dynamic_quarantine_handoff_schema,
    save_dynamic_quarantine_handoff_event,
)
from iot_discovery.dynamic_scoped_grant_runtime import (
    ensure_dynamic_scoped_grant_schema,
    save_dynamic_scoped_grant_event,
)
from iot_discovery.dynamic_scoped_session_runtime import (
    ensure_dynamic_scoped_session_schema,
    save_dynamic_scoped_session_event,
)
from iot_discovery.persistence import SQLiteStore


def _schema_version(path) -> str:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _seed_v19(store: SQLiteStore) -> tuple[int, int]:
    link_id = store.save_dynamic_execution_link_event({
        "recorded_at": "2026-10-01T12:00:00+00:00",
        "profile_id": "dynamic-test",
        "action": "linked",
        "evidence_fingerprint": "link-evidence",
        "profile": {"profile_id": "dynamic-test"},
    })
    transition_id = store.save_dynamic_physical_transition_event({
        "recorded_at": "2026-10-01T12:01:00+00:00",
        "profile_id": "dynamic-test",
        "action": "quarantine_released",
        "link_event_id": link_id,
        "link_evidence_fingerprint": "link-evidence",
        "evidence_fingerprint": "transition-evidence",
        "profile": {"profile_id": "dynamic-test"},
    })
    ensure_dynamic_activation_schema(store.path)
    activation_id = save_dynamic_activation_event(store.path, {
        "recorded_at": "2026-10-01T12:02:00+00:00",
        "profile_id": "dynamic-test",
        "action": "activation_recorded",
        "link_event_id": link_id,
        "transition_event_id": transition_id,
        "link_evidence_fingerprint": "link-evidence",
        "evidence_fingerprint": "activation-evidence",
        "profile": {"profile_id": "dynamic-test"},
        "arm_recorded": True,
        "activation_recorded": True,
        "runtime_quarantine_enforced": True,
        "physical_control_transition_performed": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    })
    ensure_dynamic_authority_schema(store.path)
    authority_id = save_dynamic_authority_eligibility_event(store.path, {
        "recorded_at": "2026-10-01T12:03:00+00:00",
        "profile_id": "dynamic-test",
        "action": "eligibility_recorded",
        "registration_contract_id": "registration-1",
        "registration_evidence_fingerprint": "registration-evidence",
        "activation_event_id": activation_id,
        "activation_evidence_fingerprint": "activation-evidence",
        "link_event_id": link_id,
        "transition_event_id": transition_id,
        "evidence_fingerprint": "authority-evidence",
        "profile": {"profile_id": "dynamic-test"},
        "record": {"profile_id": "dynamic-test"},
        "eligibility_recorded": True,
        "metadata_only": True,
        "runtime_quarantine_enforced": True,
        "grant_issuance_supported": False,
        "control_grant_issued": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    })
    ensure_dynamic_grant_bridge_schema(store.path)
    bridge_id = save_dynamic_grant_bridge_event(store.path, {
        "recorded_at": "2026-10-01T12:04:00+00:00",
        "profile_id": "dynamic-test",
        "action": "bridge_prepared",
        "authority_eligibility_event_id": authority_id,
        "authority_eligibility_evidence_fingerprint": "authority-evidence",
        "registration_evidence_fingerprint": "registration-evidence",
        "activation_event_id": activation_id,
        "link_event_id": link_id,
        "transition_event_id": transition_id,
        "device_id": "device-1",
        "adapter_id": "kasa-local",
        "operation": "power.set",
        "parameters": {"on": False},
        "intent_digest": "target-intent-evidence",
        "expires_at": "2026-10-01T12:06:00+00:00",
        "ttl_seconds": 120,
        "evidence_fingerprint": "bridge-evidence",
        "profile": {"profile_id": "dynamic-test"},
        "bridge_prepared": True,
        "metadata_only": True,
        "runtime_quarantine_enforced": True,
        "grant_issuance_supported": False,
        "control_grant_issued": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    })
    ensure_dynamic_quarantine_handoff_schema(store.path)
    handoff_id = save_dynamic_quarantine_handoff_event(store.path, {
        "recorded_at": "2026-10-01T12:04:30+00:00",
        "profile_id": "dynamic-test",
        "action": "handoff_authorized",
        "grant_bridge_event_id": bridge_id,
        "grant_bridge_evidence_fingerprint": "bridge-evidence",
        "authority_eligibility_event_id": authority_id,
        "registration_evidence_fingerprint": "registration-evidence",
        "activation_event_id": activation_id,
        "link_event_id": link_id,
        "transition_event_id": transition_id,
        "intent_digest": "target-intent-evidence",
        "scope_digest": "scope-evidence",
        "expires_at": "2026-10-01T12:06:00+00:00",
        "evidence_fingerprint": "handoff-evidence",
        "profile": {"profile_id": "dynamic-test"},
        "handoff_authorized": True,
        "metadata_only": True,
        "runtime_quarantine_enforced": True,
        "grant_issuance_supported": False,
        "control_grant_issued": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    })
    ensure_dynamic_scoped_session_schema(store.path)
    session_id = save_dynamic_scoped_session_event(store.path, {
        "recorded_at": "2026-10-01T12:05:00+00:00",
        "profile_id": "dynamic-test",
        "action": "session_authorized",
        "handoff_event_id": handoff_id,
        "handoff_evidence_fingerprint": "handoff-evidence",
        "grant_bridge_event_id": bridge_id,
        "authority_eligibility_event_id": authority_id,
        "registration_evidence_fingerprint": "registration-evidence",
        "activation_event_id": activation_id,
        "link_event_id": link_id,
        "transition_event_id": transition_id,
        "device_id": "device-1",
        "adapter_id": "kasa-local",
        "handoff_scope_digest": "scope-evidence",
        "session_fingerprint": "session-fingerprint",
        "target_intent_digest": "target-intent-evidence",
        "commands": [{
            "purpose": "target",
            "operation": "power.set",
            "parameters": {"on": False},
            "intent_digest": "target-intent-evidence",
        }],
        "expires_at": "2026-10-01T12:06:00+00:00",
        "evidence_fingerprint": "session-evidence",
        "session": {
            "session_id": "dynamic-test:device-1",
            "profile_id": "dynamic-test",
            "created_at": "2026-10-01T12:05:00Z",
            "device_id": "device-1",
            "device_name": "Test",
            "adapter_id": "kasa-local",
            "operation": "power.set",
            "state_provider_id": "kasa-local",
            "target_parameters": {"on": False},
            "baseline_parameters": {"on": True},
            "state_key": "power.on",
            "baseline_value": True,
            "target_value": False,
            "baseline_state": {"power.on": True},
            "recovery_commands": [{"operation": "power.set", "parameters": {"on": True}}],
            "allowed_operations": ["power.set"],
        },
        "session_authorized": True,
        "metadata_only": True,
        "fresh_baseline_bound": True,
        "exact_command_intents_required": True,
        "generic_control_policy_reuse_allowed": False,
        "dedicated_scoped_authorization_required": True,
        "runtime_quarantine_enforced": True,
        "runtime_link_preservation_supported": False,
        "control_grant_issuance_supported": False,
        "control_grant_issued": False,
        "execution_supported": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    })
    ensure_dynamic_scoped_grant_schema(store.path)
    grant_id = save_dynamic_scoped_grant_event(store.path, {
        "recorded_at": "2026-10-01T12:05:10+00:00",
        "profile_id": "dynamic-test",
        "action": "grant_issued",
        "scoped_session_event_id": session_id,
        "scoped_session_evidence_fingerprint": "session-evidence",
        "handoff_event_id": handoff_id,
        "grant_bridge_event_id": bridge_id,
        "authority_eligibility_event_id": authority_id,
        "registration_evidence_fingerprint": "registration-evidence",
        "activation_event_id": activation_id,
        "link_event_id": link_id,
        "transition_event_id": transition_id,
        "session_fingerprint": "session-fingerprint",
        "device_id": "device-1",
        "adapter_id": "kasa-local",
        "command_purpose": "target",
        "operation": "power.set",
        "parameters": {"on": False},
        "intent_digest": "target-intent-evidence",
        "token_digest": "a" * 64,
        "expires_at": "2026-10-01T12:05:40Z",
        "evidence_fingerprint": "grant-evidence",
        "grant_issued": True,
        "target_only_issuance": True,
        "single_use": True,
        "raw_token_persisted": False,
        "restart_invalidates_token": True,
        "generic_control_policy_reuse_allowed": False,
        "runtime_quarantine_enforced": True,
        "runtime_link_preservation_supported": False,
        "execution_supported": False,
        "execution_authority_available": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    })
    return session_id, grant_id


def _admission_event(session_id: int, grant_id: int) -> dict:
    return {
        "recorded_at": "2026-10-01T12:05:20+00:00",
        "profile_id": "dynamic-test",
        "action": "execution_admitted",
        "scoped_grant_event_id": grant_id,
        "scoped_grant_evidence_fingerprint": "grant-evidence",
        "scoped_session_event_id": session_id,
        "handoff_event_id": 1,
        "grant_bridge_event_id": 1,
        "authority_eligibility_event_id": 1,
        "registration_evidence_fingerprint": "registration-evidence",
        "activation_event_id": 1,
        "link_event_id": 1,
        "transition_event_id": 1,
        "session_fingerprint": "session-fingerprint",
        "device_id": "device-1",
        "adapter_id": "kasa-local",
        "command_purpose": "target",
        "operation": "power.set",
        "parameters": {"on": False},
        "intent_digest": "target-intent-evidence",
        "token_digest": "a" * 64,
        "grant_expires_at": "2026-10-01T12:05:40Z",
        "evidence_fingerprint": "admission-evidence",
        "grant_token_consumed": True,
        "token_replay_blocked": True,
        "raw_token_persisted": False,
        "read_only_decision": True,
        "execution_supported": False,
        "provider_write_allowed": False,
        "provider_write_performed": False,
        "execution_authority_available": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


def _fix_upstream_ids(path, event: dict, grant_id: int) -> dict:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            """
            SELECT scoped_session_event_id, handoff_event_id, grant_bridge_event_id,
                   authority_eligibility_event_id, activation_event_id, link_event_id,
                   transition_event_id
            FROM dynamic_scoped_grant_events WHERE id = ?
            """,
            (grant_id,),
        ).fetchone()
    assert row is not None
    keys = [
        "scoped_session_event_id", "handoff_event_id", "grant_bridge_event_id",
        "authority_eligibility_event_id", "activation_event_id", "link_event_id",
        "transition_event_id",
    ]
    for key, value in zip(keys, row):
        event[key] = int(value)
    return event


def test_v19_to_v20_migration_is_additive_and_healthy(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    session_id, grant_id = _seed_v19(store)

    assert _schema_version(path) == "19"
    ensure_dynamic_execution_admission_schema(path)
    assert _schema_version(path) == str(DYNAMIC_EXECUTION_ADMISSION_SCHEMA_VERSION)

    with sqlite3.connect(path) as connection:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dynamic_execution_admission_events'"
        ).fetchone()
        quick = connection.execute("PRAGMA quick_check").fetchone()
        grant_count = connection.execute(
            "SELECT COUNT(*) FROM dynamic_scoped_grant_events"
        ).fetchone()
    assert table == ("dynamic_execution_admission_events",)
    assert quick == ("ok",)
    assert grant_count == (1,)

    event = _fix_upstream_ids(path, _admission_event(session_id, grant_id), grant_id)
    event_id = save_dynamic_execution_admission_event(path, event)
    assert event_id > 0


def test_execution_admission_round_trip_blocks_raw_token_and_duplicate_grant_receipt(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    session_id, grant_id = _seed_v19(store)
    ensure_dynamic_execution_admission_schema(path)
    event = _fix_upstream_ids(path, _admission_event(session_id, grant_id), grant_id)

    event_id = save_dynamic_execution_admission_event(path, event)
    rows = dynamic_execution_admission_events(path, latest_only=False, limit=100)
    assert len(rows) == 1
    assert rows[0]["event_id"] == event_id
    assert rows[0]["action"] == "execution_admitted"
    assert dynamic_execution_admission_event(path, event_id)["token_digest"] == "a" * 64
    assert dynamic_execution_admission_event(path, 999999) is None

    duplicate = dict(event)
    duplicate["evidence_fingerprint"] = "another-receipt"
    with pytest.raises(sqlite3.IntegrityError):
        save_dynamic_execution_admission_event(path, duplicate)

    unsafe = dict(event)
    unsafe["token"] = "raw-token-must-never-persist"
    with pytest.raises(ValueError, match="must never be persisted"):
        save_dynamic_execution_admission_event(path, unsafe)

    with sqlite3.connect(path) as connection:
        raw = connection.execute(
            "SELECT event_json FROM dynamic_execution_admission_events WHERE id = ?",
            (event_id,),
        ).fetchone()[0]
    assert "raw-token-must-never-persist" not in raw
    assert json.loads(raw)["raw_token_persisted"] is False


def test_execution_admission_foreign_keys_bind_exact_v19_grant_and_v18_session(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    session_id, grant_id = _seed_v19(store)
    ensure_dynamic_execution_admission_schema(path)

    event = _fix_upstream_ids(path, _admission_event(session_id, grant_id), grant_id)
    event["scoped_grant_event_id"] = 999999
    with pytest.raises(sqlite3.IntegrityError):
        save_dynamic_execution_admission_event(path, event)

    event = _fix_upstream_ids(path, _admission_event(session_id, grant_id), grant_id)
    event["scoped_session_event_id"] = 999998
    with pytest.raises(sqlite3.IntegrityError):
        save_dynamic_execution_admission_event(path, event)
