from __future__ import annotations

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
    DYNAMIC_QUARANTINE_HANDOFF_SCHEMA_VERSION,
    dynamic_quarantine_handoff_event,
    dynamic_quarantine_handoff_events,
    ensure_dynamic_quarantine_handoff_schema,
    save_dynamic_quarantine_handoff_event,
)
from iot_discovery.persistence import SQLiteStore


def _schema_version(path) -> str:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _seed_v16_evidence(store: SQLiteStore) -> tuple[int, int, int, int, int]:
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
        "intent_digest": "intent-evidence",
        "expires_at": "2026-10-01T12:05:00+00:00",
        "ttl_seconds": 60,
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
    return link_id, transition_id, activation_id, authority_id, bridge_id


def _handoff_event(
    link_id: int,
    transition_id: int,
    activation_id: int,
    authority_id: int,
    bridge_id: int,
    *,
    action: str,
) -> dict:
    return {
        "recorded_at": "2026-10-01T12:04:10+00:00",
        "profile_id": "dynamic-test",
        "action": action,
        "grant_bridge_event_id": bridge_id,
        "grant_bridge_evidence_fingerprint": "bridge-evidence",
        "authority_eligibility_event_id": authority_id,
        "registration_evidence_fingerprint": "registration-evidence",
        "activation_event_id": activation_id,
        "link_event_id": link_id,
        "transition_event_id": transition_id,
        "device_id": "device-1",
        "adapter_id": "kasa-local",
        "operations": ["power.set"],
        "parameters": {"on": False},
        "intent_digest": "intent-evidence",
        "scope_digest": "scope-evidence",
        "expires_at": "2026-10-01T12:05:00+00:00",
        "evidence_fingerprint": f"handoff-evidence-{action}",
        "profile": {"profile_id": "dynamic-test"},
        "handoff_authorized": action == "handoff_authorized",
        "metadata_only": True,
        "exact_scope_required": True,
        "generic_control_policy_reuse_allowed": False,
        "dedicated_scoped_authorization_required": True,
        "runtime_quarantine_enforced": True,
        "runtime_link_preservation_supported": False,
        "grant_issuance_supported": False,
        "control_grant_issued": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


def test_v16_to_v17_migration_is_additive_and_healthy(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    link_id, transition_id, activation_id, authority_id, bridge_id = _seed_v16_evidence(store)

    assert _schema_version(path) == "16"
    ensure_dynamic_quarantine_handoff_schema(path)

    assert _schema_version(path) == str(DYNAMIC_QUARANTINE_HANDOFF_SCHEMA_VERSION)
    with sqlite3.connect(path) as connection:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dynamic_quarantine_handoff_events'"
        ).fetchone()
        quick_check = connection.execute("PRAGMA quick_check").fetchone()
        bridge_count = connection.execute(
            "SELECT COUNT(*) FROM dynamic_grant_bridge_events"
        ).fetchone()
        authority_count = connection.execute(
            "SELECT COUNT(*) FROM dynamic_authority_eligibility_events"
        ).fetchone()
    assert table == ("dynamic_quarantine_handoff_events",)
    assert quick_check == ("ok",)
    assert bridge_count == (1,)
    assert authority_count == (1,)

    event_id = save_dynamic_quarantine_handoff_event(
        path,
        _handoff_event(
            link_id, transition_id, activation_id, authority_id, bridge_id,
            action="handoff_authorized",
        ),
    )
    assert event_id > 0


def test_quarantine_handoff_ledger_round_trips_and_latest_only_is_per_profile(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    link_id, transition_id, activation_id, authority_id, bridge_id = _seed_v16_evidence(store)
    ensure_dynamic_quarantine_handoff_schema(path)

    first_id = save_dynamic_quarantine_handoff_event(
        path,
        _handoff_event(
            link_id, transition_id, activation_id, authority_id, bridge_id,
            action="handoff_authorized",
        ),
    )
    second_id = save_dynamic_quarantine_handoff_event(
        path,
        _handoff_event(
            link_id, transition_id, activation_id, authority_id, bridge_id,
            action="handoff_cleared",
        ),
    )

    rows = dynamic_quarantine_handoff_events(path, latest_only=False, limit=100)
    assert [row["event_id"] for row in rows] == [second_id, first_id]
    assert rows[0]["action"] == "handoff_cleared"

    latest = dynamic_quarantine_handoff_events(path, latest_only=True, limit=100)
    assert len(latest) == 1
    assert latest[0]["event_id"] == second_id
    assert dynamic_quarantine_handoff_event(path, first_id)["action"] == "handoff_authorized"
    assert dynamic_quarantine_handoff_event(path, 999999) is None


def test_quarantine_handoff_ledger_foreign_keys_bind_exact_upstream_evidence(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    link_id, transition_id, activation_id, authority_id, bridge_id = _seed_v16_evidence(store)
    ensure_dynamic_quarantine_handoff_schema(path)

    event = _handoff_event(
        link_id, transition_id, activation_id, authority_id, bridge_id,
        action="handoff_authorized",
    )
    event["grant_bridge_event_id"] = 999999
    with pytest.raises(sqlite3.IntegrityError):
        save_dynamic_quarantine_handoff_event(path, event)

    event = _handoff_event(
        link_id, transition_id, activation_id, authority_id, bridge_id,
        action="handoff_authorized",
    )
    event["transition_event_id"] = 999998
    with pytest.raises(sqlite3.IntegrityError):
        save_dynamic_quarantine_handoff_event(path, event)
