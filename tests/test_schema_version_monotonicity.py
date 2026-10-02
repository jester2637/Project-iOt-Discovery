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
    ensure_dynamic_provider_write_authorization_schema,
)
from iot_discovery.dynamic_quarantine_handoff_runtime import (
    ensure_dynamic_quarantine_handoff_schema,
)
from iot_discovery.dynamic_scoped_grant_runtime import ensure_dynamic_scoped_grant_schema
from iot_discovery.dynamic_scoped_session_runtime import ensure_dynamic_scoped_session_schema
from iot_discovery.persistence import SCHEMA_VERSION, SQLiteStore


def _version(path) -> str:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _set_version(path, value: str) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
            (value,),
        )


def _migrate_to_v21(path) -> None:
    ensure_dynamic_activation_schema(path)
    ensure_dynamic_authority_schema(path)
    ensure_dynamic_grant_bridge_schema(path)
    ensure_dynamic_quarantine_handoff_schema(path)
    ensure_dynamic_scoped_session_schema(path)
    ensure_dynamic_scoped_grant_schema(path)
    ensure_dynamic_execution_admission_schema(path)
    ensure_dynamic_provider_write_authorization_schema(path)


def test_fresh_store_records_base_schema_version(tmp_path) -> None:
    path = tmp_path / "iot.db"
    SQLiteStore(path)
    assert _version(path) == str(SCHEMA_VERSION)


def test_base_store_advances_older_schema_marker(tmp_path) -> None:
    path = tmp_path / "iot.db"
    SQLiteStore(path)
    _set_version(path, "12")

    SQLiteStore(path)

    assert _version(path) == str(SCHEMA_VERSION)


def test_base_store_never_downgrades_newer_schema_marker(tmp_path) -> None:
    path = tmp_path / "iot.db"
    SQLiteStore(path)
    _migrate_to_v21(path)
    assert _version(path) == "21"

    SQLiteStore(path)

    assert _version(path) == "21"


def test_older_runtime_installer_never_downgrades_newer_schema_marker(tmp_path) -> None:
    path = tmp_path / "iot.db"
    SQLiteStore(path)
    _migrate_to_v21(path)
    assert _version(path) == "21"

    ensure_dynamic_activation_schema(path)
    ensure_dynamic_execution_admission_schema(path)

    assert _version(path) == "21"


def test_malformed_schema_marker_fails_closed(tmp_path) -> None:
    path = tmp_path / "iot.db"
    SQLiteStore(path)
    _set_version(path, "not-a-version")

    with pytest.raises(RuntimeError, match="Invalid schema_version metadata"):
        SQLiteStore(path)

    assert _version(path) == "not-a-version"
