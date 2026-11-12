"""Phase 2: operator-session-only read-only browser inventory and identity safety."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from iot_discovery import app as module
from iot_discovery.operator_sessions import OperatorSessionManager, token_digest
from iot_discovery.unified_inventory import (
    _clean_label, _mac, build_unified_inventory, read_ha_registries,
)


MAC1 = "1c:61:b4:aa:01:0f"
MAC2 = "20:33:44:55:66:77"
UUID1 = "7adcad5d-916f-42c6-8c5d-eae5b808d350"


def project(pid, mac, name="Master Spotlight"):
    return {
        "id": pid,
        "names": [name],
        "area": "Upstairs",
        "mac_addresses": [mac],
        "model": "HS220",
        "metadata": {"kasa": {"authenticated_alias": name}},
    }


def ha(hid, mac, name="Master Spotlight"):
    return {
        "id": hid, "name": name, "name_by_user": None,
        "manufacturer": "TP-LINK", "model": "HS220(US)",
        "connections": [["mac", mac]],
    }


def entity(hid, eid="light.master_spotlight", platform="tplink",
           disabled_by=None, hidden_by=None):
    return {
        "device_id": hid, "entity_id": eid, "platform": platform,
        "disabled_by": disabled_by, "hidden_by": hidden_by
    }


def fixtures(tmp_path):
    storage = tmp_path / "storage"
    storage.mkdir()
    (storage / "core.device_registry").write_text(json.dumps({
        "data": {"devices": [
            ha("private-ha-uuid", MAC1),
            {"id": "cloud-secret-id", "connections": [], "name": "Cloud",
             "manufacturer": "SmartThings", "identifiers": [["smartthings", UUID1]]},
        ]}
    }), encoding="utf-8")
    (storage / "core.entity_registry").write_text(json.dumps({
        "data": {"entities": [
            entity("private-ha-uuid"), entity("private-ha-uuid", "sensor.signal", disabled_by="integration"),
            entity("cloud-secret-id", "switch.cloud", platform="smartthings"),
        ]}
    }), encoding="utf-8")
    (storage / "core.config_entries").write_text("do-not-read-token-123", encoding="utf-8")
    return storage


def test_exact_match_count_ignores_cloud_and_disabled_entities():
    data = build_unified_inventory(
        [project("private-project-id", MAC1)],
        [ha("private-ha-uuid", MAC1), {"id": "cloud-secret-id", "connections": []}],
        [entity("private-ha-uuid"), entity("private-ha-uuid", "sensor.off", disabled_by="integration")],
    )
    assert data["counts"] == {
        "project_devices": 1, "ha_devices": 2, "ha_entities": 2,
        "confirmed": 1, "confirmed_with_enabled_entities": 1,
        "ambiguous": 0, "ha_mac_unmatched": 0, "ha_without_mac": 1,
    }
    public = json.dumps(data)
    for secret in ("private-ha-uuid", "private-project-id", MAC1.replace(":", ""), MAC1, UUID1):
        assert secret not in public
    assert data["devices"][0]["name"] == "Master Spotlight"
    assert data["devices"][0]["status"] == "registered_not_live_checked"
    assert data["devices"][0]["match"] == "confirmed_unique_mac"
    assert data["devices"][0]["enabled_entity_count"] == 1


def test_ambiguous_duplicate_mac_cannot_enter_confirmed_view():
    for projects, has in [
        ([project("p1", MAC1), project("p2", MAC1)], [ha("h1", MAC1)]),
        ([project("p1", MAC1)], [ha("h1", MAC1), ha("h2", MAC1)]),
        ([project("p1", MAC1), project("p2", MAC2)],
         [{**ha("h1", MAC1), "connections": [["mac", MAC1], ["mac", MAC2]]}]),
    ]:
        result = build_unified_inventory(projects, has, [])
        assert result["counts"]["confirmed"] == 0
        assert result["counts"]["ambiguous"] >= 1
        assert result["devices"] == []


def test_names_and_ips_never_prove_identity():
    result = build_unified_inventory(
        [project("p1", MAC1, "Kitchen")],
        [ha("h1", MAC2, "Kitchen")], []
    )
    assert result["counts"]["confirmed"] == 0
    assert result["counts"]["ha_mac_unmatched"] == 1


def test_sensitive_label_scrubbing():
    for raw in (
        MAC1, MAC1.replace(":", ""), "Physical Device " + MAC1,
        UUID1, "Thing " + UUID1, UUID1.replace("-", ""),
        "Thing " + UUID1.replace("-", ""), MAC1.replace(":", "") + " device",
        "192.168.99.129",
        "Camera at 192.168.99.129",
        "https://camera.local/token=secret",
    ):
        assert _clean_label(raw) == ""
    assert _clean_label("Master Spotlight") == "Master Spotlight"
    assert _mac("01:00:5e:00:00:01") is None


def test_registry_reader_only_reads_allowlisted_files(tmp_path):
    storage = fixtures(tmp_path)
    before = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in storage.iterdir()
    }
    devices, entities = read_ha_registries(storage)
    assert len(devices) == 2 and len(entities) == 3
    assert before == {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in storage.iterdir()
    }


def test_symlink_registry_refused(tmp_path):
    storage = fixtures(tmp_path)
    (storage / "core.device_registry").unlink()
    actual = tmp_path / "external_device_registry.json"
    actual.write_text(json.dumps({"data": {"devices": []}}))
    (storage / "core.device_registry").symlink_to(actual)
    with pytest.raises(ValueError, match="unavailable"):
        read_ha_registries(storage)


def _fake_devices():
    class FakeDevice:
        def model_dump(self, mode):
            assert mode == "json"
            return project("private-project-id", MAC1)
    class FakeRegistry:
        async def list_devices(self):
            return [FakeDevice()]
    return FakeRegistry()


def _paired_operator(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_UNIFIED_INVENTORY_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_HA_STORAGE_DIR", str(fixtures(tmp_path)))
    ticket = tmp_path / "ticket.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(ticket))
    ticket.write_text(json.dumps({
        "version": 1, "token_digest": token_digest("482731"),
        "created_at": time.time(), "expires_at": time.time() + 120,
    }))
    monkeypatch.setattr(module, "operator_sessions", OperatorSessionManager())
    monkeypatch.setattr(module, "registry", _fake_devices())


def test_unified_inventory_fails_closed_when_feature_disabled(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_UNIFIED_INVENTORY_ENABLED", raising=False)
    with TestClient(module.app, base_url="https://iot.test") as client:
        assert client.get("/operator/unified-inventory").status_code == 503
        assert client.get("/operator/unified-inventory/view").status_code == 503


def test_unified_inventory_requires_real_operator_cookie(monkeypatch, tmp_path):
    _paired_operator(monkeypatch, tmp_path)
    with TestClient(module.app, base_url="https://iot.test") as client:
        denied = client.get("/operator/unified-inventory")
        assert denied.status_code == 403
        assert client.get("/operator/unified-inventory/view").status_code == 403
        assert "private-project-id" not in denied.text
        pairing = client.post("/operator/pair", json={"token": "482731"})
        assert pairing.status_code == 200
        response = client.get("/operator/unified-inventory")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store, private"
        assert response.headers["vary"] == "Cookie"
        assert response.headers["x-content-type-options"] == "nosniff"
        content = response.json()
        assert content["counts"]["confirmed"] == 1
        assert len(content["devices"]) == 1
        text = response.text
        assert "Master Spotlight" in text
        for value in ("private-ha-uuid", "private-project-id", MAC1, UUID1,
                      "do-not-read-token-123", "cloud-secret-id"):
            assert value not in text
        page = client.get("/operator/unified-inventory/view")
        assert page.status_code == 200
        assert "Unified Inventory" in page.text
        assert "default-src 'none'" in page.headers["content-security-policy"]
        assert "no-store" in page.headers["cache-control"]
        assert client.get("/operator/unified-inventory/view").status_code == 200


def test_expired_or_insecure_operator_session_not_accepted(monkeypatch, tmp_path):
    _paired_operator(monkeypatch, tmp_path)
    with TestClient(module.app, base_url="https://iot.test") as client:
        assert client.post("/operator/pair", json={"token": "482731"}).status_code == 200
        http = TestClient(module.app, base_url="http://192.168.99.129")
        # Reuse cookie on insecure different origin; forbidden regardless of content.
        http.cookies.update(client.cookies)
        assert http.get("/operator/unified-inventory").status_code == 403


def test_browser_script_cannot_render_raw_html_or_call_control_endpoints():
    static = Path(__file__).resolve().parents[1] / "src" / "iot_discovery" / "static"
    script = (static / "unified-inventory.js").read_text(encoding="utf-8")
    html = (static / "unified-inventory.html").read_text(encoding="utf-8")
    assert 'fetch("/operator/unified-inventory"' in script
    assert '.textContent =' in script
    assert ".innerHTML =" not in script
    assert "POST" not in script and "PUT" not in script and "DELETE" not in script
    assert "/execute" not in script and "/quick-control" not in script
    assert "<script src=" in html
    assert "type=\"password\"" not in html
    assert "Confirmed local-to-Home Assistant identity links" in html


def test_unified_inventory_get_only_and_no_credential_fallback(monkeypatch, tmp_path):
    _paired_operator(monkeypatch, tmp_path)
    with TestClient(module.app, base_url="https://iot.test") as client:
        assert client.post("/operator/pair", json={"token": "482731"}).status_code == 200
        assert client.post("/operator/unified-inventory", json={}).status_code == 405
        assert client.get("/operator/unified-inventory").status_code == 200
        # Removing the HA storage path makes the route fail closed even though
        # the operator session remains valid. No magic fallback to HA secrets.
        monkeypatch.delenv("IOT_DISCOVERY_HA_STORAGE_DIR", raising=False)
        response = client.get("/operator/unified-inventory")
        assert response.status_code == 503
        assert "iot-backups" not in response.text
        assert "private-project-id" not in response.text


def test_matching_ha_parent_does_not_confirm_unidentified_child():
    data = build_unified_inventory(
        [project("p1", MAC1)],
        [
            ha("parent", MAC1),
            {"id": "child", "connections": [], "via_device_id": "parent",
             "name": "Parent attached child"},
        ],
        [entity("child", "sensor.related")],
    )
    assert data["counts"]["confirmed"] == 1
    assert data["counts"]["ha_without_mac"] == 1
    assert all(d["name"] != "Parent attached child" for d in data["devices"])
