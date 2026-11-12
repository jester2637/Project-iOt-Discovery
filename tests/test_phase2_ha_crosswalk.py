"""No-device Phase 2 crosswalk tests: exact MAC, collision safety, privacy."""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "phase2_ha_crosswalk.py"
SPEC = importlib.util.spec_from_file_location("ha_crosswalk", SCRIPT)
assert SPEC and SPEC.loader
cross = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cross)


def project(device_id, *macs, name="Same Name"):
    return {
        "id": device_id, "mac_addresses": list(macs),
        "names": [name], "ip_addresses": ["192.168.1.5"],
        "last_seen": "2026-11-11T18:00:00+00:00",
    }


def ha(device_id, *connections, name="Same Name", disabled_by=None):
    return {"id": device_id, "connections": list(connections),
            "name": name, "disabled_by": disabled_by}


def entity(device_id, entity_id="switch.test", platform="tplink", disabled_by=None):
    return {"device_id": device_id, "entity_id": entity_id,
            "platform": platform, "disabled_by": disabled_by}


def test_mac_normalization_requires_valid_unicast_48_bit():
    assert cross.normalize_mac("1C-61-B4-AA-01-0f") == "1c:61:b4:aa:01:0f"
    assert cross.normalize_mac("1c61b4aa010f") == "1c:61:b4:aa:01:0f"
    assert cross.normalize_mac("1c:61:b4:aa:01:0F") == "1c:61:b4:aa:01:0f"
    for invalid in ("", "00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff",
                    "01:00:5e:00:00:01", "garbage", "aa:bb:cc:dd:ee",
                    "aa:bb:cc:dd:ee:ff:11", None, 123):
        assert cross.normalize_mac(invalid) is None


def test_exact_one_to_one_match_and_entity_enrichment():
    a = cross.crosswalk(
        [project("p1", "1c:61:b4:aa:01:0f")],
        [ha("h1", ("mac", "1C-61-B4-AA-01-0F"))],
        [
            entity("h1", "light.dimmer", "tplink"),
            entity("h1", "sensor.rssi", "tplink", disabled_by="integration"),
            entity(None, "sun.sun", "sun"),
        ],
    )
    s = a["summary"]
    assert s["confirmed_matches"] == 1
    assert s["home_assistant_entities"] == 3
    assert s["ha_entities_unbound_or_orphaned"] == 1
    assert s["confirmed_ha_entity_platforms"] == {"tplink": 1}
    assert s["confirmed_ha_devices_by_platform"] == {"tplink": 1}
    assert a["devices"][0]["status"] == "confirmed_exact_mac_one_to_one"
    assert a["devices"][0]["enabled_entity_ids"] == ["light.dimmer"]
    assert s["physical_controls_exercised"] == 0
    assert s["registries_mutated"] is False


def test_same_names_and_ips_are_not_identity_evidence():
    a = cross.crosswalk(
        [project("p1", "1c:61:b4:aa:01:0f")],
        [ha("h1", ("mac", "22:33:44:55:66:77"), name="Same Name"),
         ha("h2", ("bluetooth", "some BLE ID"), name="Same Name")],
        [],
    )
    assert a["summary"]["confirmed_matches"] == 0
    assert a["summary"]["ha_mac_without_project_match"] == 1
    assert a["summary"]["ha_without_valid_mac"] == 1
    assert a["summary"]["ha_without_valid_mac_by_entity_platform"] == {
        "(no_entities)": 1
    }


def test_duplicate_project_mac_fails_closed():
    a = cross.crosswalk(
        [project("p1", "1c:61:b4:aa:01:0f"),
         project("p2", "1c:61:b4:aa:01:0f")],
        [ha("h1", ("mac", "1c:61:b4:aa:01:0f"))], [],
    )
    assert a["summary"]["confirmed_matches"] == 0
    assert a["summary"]["ambiguous_ha_devices"] == 1
    assert a["summary"]["project_mac_collisions"] == 1
    assert a["devices"][0]["status"] == "ambiguous_multiple_project_devices"


def test_duplicate_home_assistant_mac_fails_closed():
    a = cross.crosswalk(
        [project("p1", "1c:61:b4:aa:01:0f")],
        [ha("h1", ("mac", "1c:61:b4:aa:01:0f")),
         ha("h2", ("mac", "1c:61:b4:aa:01:0f"))],
        [],
    )
    assert a["summary"]["confirmed_matches"] == 0
    assert a["summary"]["ambiguous_ha_devices"] == 2
    assert all(item["status"] == "ambiguous_multiple_ha_devices" for item in a["devices"])


def test_conflicting_multiple_macs_in_single_ha_record_fail_closed():
    a = cross.crosswalk(
        [project("p1", "1c:61:b4:aa:01:0f"),
         project("p2", "22:33:44:55:66:77")],
        [ha("h1", ("mac", "1c:61:b4:aa:01:0f"),
                    ("mac", "22:33:44:55:66:77"))], [],
    )
    assert a["summary"]["confirmed_matches"] == 0
    assert a["summary"]["ambiguous_ha_devices"] == 1


def test_reject_duplicate_device_identifiers():
    with pytest.raises(ValueError, match="duplicate"):
        cross.crosswalk([project("p1"), project("p1")], [], [])
    with pytest.raises(ValueError, match="duplicate"):
        cross.crosswalk([], [ha("h1"), ha("h1")], [])


def fixture_files(tmp_path):
    dbpath = tmp_path / "iot.sqlite3"
    db = sqlite3.connect(dbpath)
    db.execute("CREATE TABLE devices(id TEXT PRIMARY KEY, record_json TEXT)")
    db.execute("INSERT INTO devices VALUES (?, ?)", (
        "project-secret-id", json.dumps(project(
            "project-secret-id", "1c:61:b4:aa:01:0f", name="Private Master Suite"
        ))
    ))
    db.commit()
    db.close()
    store = tmp_path / "ha-storage"
    store.mkdir()
    (store / "core.device_registry").write_text(json.dumps({
        "data": {"devices": [
            ha("ha-secret-id", ("mac", "1C-61-B4-AA-01-0F"), name="Private Master Suite")
        ]}
    }))
    (store / "core.entity_registry").write_text(json.dumps({
        "data": {"entities": [
            entity("ha-secret-id", "light.private_master_suite")
        ]}
    }))
    return dbpath, store


def test_cli_aggregate_privacy_and_private_detail_permissions(tmp_path):
    dbpath, store = fixture_files(tmp_path)
    private_dir = tmp_path / "private"
    private_dir.mkdir()
    detail = private_dir / "crosswalk.json"
    cmd = [sys.executable, str(SCRIPT), "--project-db", str(dbpath),
           "--ha-storage", str(store)]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["confirmed_matches"] == 1
    assert "project-secret-id" not in result.stdout
    assert "ha-secret-id" not in result.stdout
    assert "Private Master Suite" not in result.stdout
    assert "1c:61:b4" not in result.stdout
    assert not detail.exists()
    detailed = subprocess.run(
        cmd + ["--private-output", str(detail)],
        capture_output=True, text=True, check=False
    )
    assert detailed.returncode == 0, detailed.stderr
    assert stat.S_IMODE(detail.stat().st_mode) == 0o600
    assert "project-secret-id" in detail.read_text()
    assert "ha-secret-id" in detail.read_text()
    second = subprocess.run(cmd + ["--private-output", str(detail)],
                            capture_output=True, text=True, check=False)
    assert second.returncode != 0
    assert "Refusing" not in second.stdout
    assert "ha-secret-id" not in second.stderr


def test_missing_db_cannot_create_file_or_overwrite(tmp_path):
    _, store = fixture_files(tmp_path)
    missing = tmp_path / "does-not-exist.sqlite3"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--project-db", str(missing),
         "--ha-storage", str(store)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert not missing.exists()


def test_explicit_ha_child_links_to_confirmed_parent_without_identity_merge():
    parent=ha("h1", ("mac", "1c:61:b4:aa:01:0f"))
    child=ha("child", name="Child of parent")
    child["via_device_id"]="h1"
    data=cross.crosswalk([project("p1", "1c:61:b4:aa:01:0f")],
                         [parent, child], [entity("child", "sensor.child", "tplink")])
    byid={x["ha_device_id"]:x for x in data["devices"]}
    assert data["summary"]["confirmed_matches"]==1
    assert data["summary"]["ha_child_records_linked_via_confirmed_parent"]==1
    assert byid["child"]["via_confirmed_ha_parent"] is True
    assert byid["child"]["status"]=="ha_missing_mac"
    assert byid["child"]["project_candidate_ids"]==[]


def test_no_mac_platform_breakdown_is_distinct_from_confirmed_identity():
    data=cross.crosswalk(
        [project("p1", "1c:61:b4:aa:01:0f")],
        [ha("ha1", ("mac", "1c:61:b4:aa:01:0f")), ha("cloud1")],
        [entity("cloud1", "switch.smartthings", "smartthings"),
         entity("cloud1", "sensor.smartthings", "smartthings")],
    )
    assert data["summary"]["confirmed_matches"]==1
    assert data["summary"]["ha_without_valid_mac_by_entity_platform"]=={
        "smartthings": 1
    }


def test_private_output_rejects_other_git_checkout(tmp_path):
    dbpath, store = fixture_files(tmp_path)
    other_git = tmp_path / "other-repository"
    other_git.mkdir()
    (other_git / ".git").mkdir()
    report_dir = other_git / "reports"
    report_dir.mkdir()
    destination = report_dir / "private.json"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--project-db", str(dbpath),
         "--ha-storage", str(store), "--private-output", str(destination)],
        text=True, capture_output=True, check=False,
    )
    assert result.returncode != 0
    assert not destination.exists()
