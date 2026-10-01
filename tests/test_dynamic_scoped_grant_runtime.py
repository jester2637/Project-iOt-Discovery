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
from iot_discovery.dynamic_grant_bridge_runtime import (
    ensure_dynamic_grant_bridge_schema,
    save_dynamic_grant_bridge_event,
)
from iot_discovery.dynamic_quarantine_handoff_runtime import (
    ensure_dynamic_quarantine_handoff_schema,
    save_dynamic_quarantine_handoff_event,
)
from iot_discovery.dynamic_scoped_session_runtime import (
    ensure_dynamic_scoped_session_schema,
    save_dynamic_scoped_session_event,
)
from iot_discovery.dynamic_scoped_grant_runtime import (
    DYNAMIC_SCOPED_GRANT_SCHEMA_VERSION,
    dynamic_scoped_grant_event,
    dynamic_scoped_grant_events,
    ensure_dynamic_scoped_grant_schema,
    save_dynamic_scoped_grant_event,
)
from iot_discovery.persistence import SQLiteStore


def _schema_version(path) -> str:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _seed_v18(store: SQLiteStore) -> tuple[int, int, int, int, int, int, int]:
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
        "session_fingerprint": "session-evidence",
        "target_intent_digest": "target-intent-evidence",
        "commands": [{
            "purpose": "target",
            "operation": "power.set",
            "parameters": {"on": False},
            "intent_digest": "target-intent-evidence",
        }],
        "expires_at": "2026-10-01T12:06:00+00:00",
        "evidence_fingerprint": "session-evidence-event",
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
    return link_id, transition_id, activation_id, authority_id, bridge_id, handoff_id, session_id


def _grant_event(ids: tuple[int, int, int, int, int, int, int], *, action: str) -> dict:
    link_id, transition_id, activation_id, authority_id, bridge_id, handoff_id, session_id = ids
    return {
        "recorded_at": "2026-10-01T12:05:10+00:00",
        "profile_id": "dynamic-test",
        "action": action,
        "scoped_session_event_id": session_id,
        "scoped_session_evidence_fingerprint": "session-evidence-event",
        "handoff_event_id": handoff_id,
        "grant_bridge_event_id": bridge_id,
        "authority_eligibility_event_id": authority_id,
        "registration_evidence_fingerprint": "registration-evidence",
        "activation_event_id": activation_id,
        "link_event_id": link_id,
        "transition_event_id": transition_id,
        "session_fingerprint": "session-evidence",
        "device_id": "device-1",
        "adapter_id": "kasa-local",
        "command_purpose": "target",
        "operation": "power.set",
        "parameters": {"on": False},
        "intent_digest": "target-intent-evidence",
        "token_digest": "a" * 64,
        "expires_at": "2026-10-01T12:05:40Z",
        "evidence_fingerprint": f"grant-evidence-{action}",
        "grant_issued": action == "grant_issued",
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
    }


def test_v18_to_v19_migration_is_additive_and_healthy(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    ids = _seed_v18(store)

    assert _schema_version(path) == "18"
    ensure_dynamic_scoped_grant_schema(path)
    assert _schema_version(path) == str(DYNAMIC_SCOPED_GRANT_SCHEMA_VERSION)

    with sqlite3.connect(path) as connection:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dynamic_scoped_grant_events'"
        ).fetchone()
        quick = connection.execute("PRAGMA quick_check").fetchone()
        session_count = connection.execute(
            "SELECT COUNT(*) FROM dynamic_scoped_session_events"
        ).fetchone()
    assert table == ("dynamic_scoped_grant_events",)
    assert quick == ("ok",)
    assert session_count == (1,)

    event_id = save_dynamic_scoped_grant_event(path, _grant_event(ids, action="grant_issued"))
    assert event_id > 0


def test_scoped_grant_ledger_round_trips_without_raw_token_persistence(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    ids = _seed_v18(store)
    ensure_dynamic_scoped_grant_schema(path)

    issued = save_dynamic_scoped_grant_event(path, _grant_event(ids, action="grant_issued"))
    revoked = save_dynamic_scoped_grant_event(path, _grant_event(ids, action="grant_revoked"))

    rows = dynamic_scoped_grant_events(path, latest_only=False, limit=100)
    assert [row["event_id"] for row in rows] == [revoked, issued]
    assert rows[0]["action"] == "grant_revoked"
    assert "grant" not in rows[0]
    assert "token" not in rows[0]
    assert rows[0]["token_digest"] == "a" * 64

    latest = dynamic_scoped_grant_events(path, latest_only=True, limit=100)
    assert len(latest) == 1
    assert latest[0]["event_id"] == revoked
    assert dynamic_scoped_grant_event(path, issued)["action"] == "grant_issued"
    assert dynamic_scoped_grant_event(path, 999999) is None

    unsafe = _grant_event(ids, action="grant_issued")
    unsafe["grant"] = "raw-secret-must-not-persist"
    with pytest.raises(ValueError, match="must never be persisted"):
        save_dynamic_scoped_grant_event(path, unsafe)

    with sqlite3.connect(path) as connection:
        raw = connection.execute(
            "SELECT event_json FROM dynamic_scoped_grant_events WHERE id = ?",
            (issued,),
        ).fetchone()[0]
    assert "raw-secret-must-not-persist" not in raw
    assert json.loads(raw)["raw_token_persisted"] is False


def test_scoped_grant_ledger_foreign_key_binds_exact_v18_session(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    ids = _seed_v18(store)
    ensure_dynamic_scoped_grant_schema(path)

    event = _grant_event(ids, action="grant_issued")
    event["scoped_session_event_id"] = 999999
    with pytest.raises(sqlite3.IntegrityError):
        save_dynamic_scoped_grant_event(path, event)
