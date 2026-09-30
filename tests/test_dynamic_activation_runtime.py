from __future__ import annotations

import sqlite3

import pytest

from iot_discovery.dynamic_activation_runtime import (
    DYNAMIC_ACTIVATION_SCHEMA_VERSION,
    dynamic_activation_event,
    dynamic_activation_events,
    ensure_dynamic_activation_schema,
    save_dynamic_activation_event,
)
from iot_discovery.persistence import SQLiteStore


def _schema_version(path) -> str:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _seed_link_and_transition(store: SQLiteStore) -> tuple[int, int]:
    link_id = store.save_dynamic_execution_link_event({
        "recorded_at": "2026-09-30T12:00:00+00:00",
        "profile_id": "dynamic-test",
        "action": "linked",
        "evidence_fingerprint": "link-evidence",
        "profile": {"profile_id": "dynamic-test"},
    })
    transition_id = store.save_dynamic_physical_transition_event({
        "recorded_at": "2026-09-30T12:01:00+00:00",
        "profile_id": "dynamic-test",
        "action": "quarantine_released",
        "link_event_id": link_id,
        "link_evidence_fingerprint": "link-evidence",
        "evidence_fingerprint": "transition-evidence",
        "profile": {"profile_id": "dynamic-test"},
    })
    return link_id, transition_id


def _activation_event(link_id: int, transition_id: int, *, action: str) -> dict:
    return {
        "recorded_at": "2026-09-30T12:02:00+00:00",
        "profile_id": "dynamic-test",
        "action": action,
        "link_event_id": link_id,
        "transition_event_id": transition_id,
        "link_evidence_fingerprint": "link-evidence",
        "evidence_fingerprint": f"activation-evidence-{action}",
        "profile": {"profile_id": "dynamic-test"},
        "arm_recorded": action != "arm_cleared",
        "activation_recorded": action == "activation_recorded",
        "runtime_quarantine_enforced": True,
        "physical_control_transition_performed": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


def test_v13_to_v14_migration_is_additive_and_healthy(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    link_id, transition_id = _seed_link_and_transition(store)

    assert _schema_version(path) == "13"
    ensure_dynamic_activation_schema(path)

    assert _schema_version(path) == str(DYNAMIC_ACTIVATION_SCHEMA_VERSION)
    with sqlite3.connect(path) as connection:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dynamic_activation_events'"
        ).fetchone()
        quick_check = connection.execute("PRAGMA quick_check").fetchone()
        link_count = connection.execute(
            "SELECT COUNT(*) FROM dynamic_execution_link_events"
        ).fetchone()
        transition_count = connection.execute(
            "SELECT COUNT(*) FROM dynamic_physical_transition_events"
        ).fetchone()
    assert table == ("dynamic_activation_events",)
    assert quick_check == ("ok",)
    assert link_count == (1,)
    assert transition_count == (1,)

    event_id = save_dynamic_activation_event(
        path, _activation_event(link_id, transition_id, action="arm_recorded")
    )
    assert event_id > 0


def test_activation_ledger_round_trips_and_latest_only_is_per_profile(tmp_path) -> None:
    path = tmp_path / "iot.db"
    store = SQLiteStore(path)
    link_id, transition_id = _seed_link_and_transition(store)
    ensure_dynamic_activation_schema(path)

    first_id = save_dynamic_activation_event(
        path, _activation_event(link_id, transition_id, action="arm_recorded")
    )
    second_id = save_dynamic_activation_event(
        path, _activation_event(link_id, transition_id, action="activation_recorded")
    )

    rows = dynamic_activation_events(path, latest_only=False, limit=100)
    assert [row["event_id"] for row in rows] == [second_id, first_id]
    assert rows[0]["action"] == "activation_recorded"

    latest = dynamic_activation_events(path, latest_only=True, limit=100)
    assert len(latest) == 1
    assert latest[0]["event_id"] == second_id
    assert dynamic_activation_event(path, first_id)["action"] == "arm_recorded"
    assert dynamic_activation_event(path, 999999) is None


def test_activation_ledger_foreign_keys_bind_exact_evidence(tmp_path) -> None:
    path = tmp_path / "iot.db"
    SQLiteStore(path)
    ensure_dynamic_activation_schema(path)

    event = _activation_event(999, 998, action="arm_recorded")
    with pytest.raises(sqlite3.IntegrityError):
        save_dynamic_activation_event(path, event)
