"""Preflight must agree with independent exact-MAC matcher before activation."""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location(
    "phase2_unified_preflight", SCRIPTS / "phase2_unified_preflight.py"
)
assert SPEC and SPEC.loader
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


def fixtures(tmp_path: Path):
    db = tmp_path / "iot.sqlite3"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE devices(id TEXT PRIMARY KEY,record_json TEXT)")
    con.execute("INSERT INTO devices VALUES(?,?)", (
        "private-id", json.dumps({
            "id": "private-id", "names": ["Office"],
            "mac_addresses": ["1c:61:b4:aa:01:0f"],
            "area": "Office", "metadata": {},
        })
    ))
    con.commit()
    con.close()
    storage = tmp_path / "storage"
    storage.mkdir()
    (storage / "core.device_registry").write_text(json.dumps({
        "data": {"devices": [
            {"id": "secret-ha-id", "name": "Office",
             "connections": [["mac", "1c:61:b4:aa:01:0f"]]},
        ]}
    }))
    (storage / "core.entity_registry").write_text(json.dumps({
        "data": {"entities": [
            {"entity_id": "switch.office", "device_id": "secret-ha-id",
             "platform": "tplink", "disabled_by": None},
        ]}
    }))
    return db, storage


def test_preflight_confirms_two_independent_matchers(tmp_path):
    db, storage = fixtures(tmp_path)
    report = m.preflight(db, storage)
    assert report["ready_for_authorized_activation"] is True
    assert report["counts"]["confirmed"] == 1
    assert all(report["checks"].values())
    public = json.dumps(report)
    assert "private-id" not in public
    assert "secret-ha-id" not in public
    assert "1c:61:b4" not in public
    assert report["device_commands_sent"] == 0


def test_preflight_refuses_divergent_match_counts(tmp_path, monkeypatch):
    db, storage = fixtures(tmp_path)
    original = m.build_unified_inventory

    def misleading(*args):
        result = original(*args)
        result["counts"]["confirmed"] = 12
        return result

    monkeypatch.setattr(m, "build_unified_inventory", misleading)
    report = m.preflight(db, storage)
    assert report["ready_for_authorized_activation"] is False
    assert report["checks"]["confirmed_equal"] is False
