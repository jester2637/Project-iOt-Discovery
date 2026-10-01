from __future__ import annotations

import sqlite3

import pytest

from iot_discovery.dynamic_activation_runtime import (
    ensure_dynamic_activation_schema,
    save_dynamic_activation_event,
)
from iot_discovery.dynamic_authority_runtime import (
    DYNAMIC_AUTHORITY_SCHEMA_VERSION,
    dynamic_authority_eligibility_event,
    dynamic_authority_eligibility_events,
    ensure_dynamic_authority_schema,
    save_dynamic_authority_eligibility_event,
)
from iot_discovery.persistence import SQLiteStore


def _schema_version(path) -> str:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _seed_evidence(store: SQLiteStore) -> tuple[int, int, int]:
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
    return link_id, transition_id, activation_id


def _eligibility_event(
    link_id: int,
    transition_id: int,
    activation_id: int,
    *,
    action: str,
) -> dict:
    return {
        "recorded_at": "2026-10-01T12:03:00+00:00",
        "profile_id": "dynamic-test",
        "action": action,
        "registration_contract_id": "registration-1",
        "promotion_record_id": "promotion-1",
        "candidate_profile_id": "candidate-1",
        "activation_decision_id": 7,
        "registration_activation_evidence_fingerprint": "registration-activation-evidence",
        "registration_evidence_fingerprint": "registration-evidence",
        "activation_event_id": activation_id,
        "activation_evidence_fingerprint": "activation-evidence",
        "link_event_id": link_id,
        "transition_event_id": transition_id,
        "evidence_fingerprint": f"authority-evidence-{action}",
        "profile": {"profile_id": "dynamic-test"},
        "record": {"profile_id": "dynamic-test"},
        "eligibility_recorded": action == "eligibility_recorded",
        "metadata_only": True,
        "runtime_quarantine_enforced": True,
        "grant_issuance_supported": False,
        "control_grant_issued": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


def test_v14_to_v15_migration_is_additive_and_healthy(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    link_id, transition_id, activation_id = _seed_evidence(store)

    assert _schema_version(path) == "14"
    ensure_dynamic_authority_schema(path)

    assert _schema_version(path) == str(DYNAMIC_AUTHORITY_SCHEMA_VERSION)
    with sqlite3.connect(path) as connection:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dynamic_authority_eligibility_events'"
        ).fetchone()
        quick_check = connection.execute("PRAGMA quick_check").fetchone()
        link_count = connection.execute(
            "SELECT COUNT(*) FROM dynamic_execution_link_events"
        ).fetchone()
        transition_count = connection.execute(
            "SELECT COUNT(*) FROM dynamic_physical_transition_events"
        ).fetchone()
        activation_count = connection.execute(
            "SELECT COUNT(*) FROM dynamic_activation_events"
        ).fetchone()
    assert table == ("dynamic_authority_eligibility_events",)
    assert quick_check == ("ok",)
    assert link_count == (1,)
    assert transition_count == (1,)
    assert activation_count == (1,)

    event_id = save_dynamic_authority_eligibility_event(
        path,
        _eligibility_event(
            link_id, transition_id, activation_id, action="eligibility_recorded"
        ),
    )
    assert event_id > 0


def test_authority_eligibility_ledger_round_trips_and_latest_only_is_per_profile(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    link_id, transition_id, activation_id = _seed_evidence(store)
    ensure_dynamic_authority_schema(path)

    first_id = save_dynamic_authority_eligibility_event(
        path,
        _eligibility_event(
            link_id, transition_id, activation_id, action="eligibility_recorded"
        ),
    )
    second_id = save_dynamic_authority_eligibility_event(
        path,
        _eligibility_event(
            link_id, transition_id, activation_id, action="eligibility_cleared"
        ),
    )

    rows = dynamic_authority_eligibility_events(path, latest_only=False, limit=100)
    assert [row["event_id"] for row in rows] == [second_id, first_id]
    assert rows[0]["action"] == "eligibility_cleared"

    latest = dynamic_authority_eligibility_events(path, latest_only=True, limit=100)
    assert len(latest) == 1
    assert latest[0]["event_id"] == second_id
    assert dynamic_authority_eligibility_event(path, first_id)["action"] == "eligibility_recorded"
    assert dynamic_authority_eligibility_event(path, 999999) is None


def test_authority_eligibility_ledger_foreign_keys_bind_exact_evidence(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    _seed_evidence(store)
    ensure_dynamic_authority_schema(path)

    event = _eligibility_event(999, 998, 997, action="eligibility_recorded")
    with pytest.raises(sqlite3.IntegrityError):
        save_dynamic_authority_eligibility_event(path, event)
