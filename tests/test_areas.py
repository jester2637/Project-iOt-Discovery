import asyncio
import sqlite3

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.areas import build_area_inventory
from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.models import DeviceRecord, DiscoverySource, Observation
from iot_discovery.operator_sessions import OperatorSessionStatus
from iot_discovery.persistence import SCHEMA_VERSION, SQLiteStore
from iot_discovery.registry import DeviceRegistry


def authenticated_operator(*args, **kwargs):
    return OperatorSessionStatus(
        authenticated=True,
        expires_at="2099-01-01T00:00:00Z",
        csrf_required=True,
        reason="Operator session accepted.",
    )

def test_v4_override_schema_migrates_area_without_losing_row(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as connection:
        connection.executescript("""
        CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO schema_meta(key, value) VALUES('schema_version', '4');
        CREATE TABLE devices (id TEXT PRIMARY KEY, created_at TEXT, last_seen TEXT, record_json TEXT);
        CREATE TABLE device_overrides (
            device_id TEXT PRIMARY KEY, name TEXT, category TEXT, device_type TEXT,
            capabilities_json TEXT NOT NULL DEFAULT '[]', note TEXT, updated_at TEXT NOT NULL
        );
        INSERT INTO device_overrides(device_id, name, capabilities_json, note, updated_at)
        VALUES('device-1', 'Desk Lamp', '[]', 'keep me', '2026-01-01T00:00:00Z');
        """)
    store = SQLiteStore(path)
    with sqlite3.connect(path) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(device_overrides)")}
        version = connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]
    assert "area" in columns
    assert int(version) == SCHEMA_VERSION == 11
    loaded = store.load_device_override("device-1")
    assert loaded["name"] == "Desk Lamp"
    assert loaded["note"] == "keep me"
    assert loaded["area"] is None

def test_registry_area_persists_and_area_only_update_preserves_override(tmp_path):
    store = SQLiteStore(tmp_path / "iot.db")
    registry = DeviceRegistry(store)
    device = asyncio.run(registry.ingest(Observation(
        source=DiscoverySource.KASA,
        names={"Desk Lamp"},
        ip_addresses={"192.168.1.50"},
        mac_addresses={"aa:bb:cc:dd:ee:ff"},
        capabilities={"kasa.local", "power.switch"},
    )))
    asyncio.run(registry.set_override(
        device.id, name="Reading Lamp", category="lighting",
        device_type="switch", area="Office", capabilities={"custom.cap"}, note="north wall",
    ))
    updated = asyncio.run(registry.set_area(device.id, "Living Room"))
    assert updated.area == "Living Room"
    override = asyncio.run(registry.overrides())[0]
    assert override["name"] == "Reading Lamp"
    assert override["category"] == "lighting"
    assert override["device_type"] == "switch"
    assert override["capabilities"] == {"custom.cap"}
    assert override["note"] == "north wall"
    restarted = DeviceRegistry(SQLiteStore(tmp_path / "iot.db"))
    restored = asyncio.run(restarted.list_devices())[0]
    assert restored.area == "Living Room"
    assert restored.display_name == "Reading Lamp"

def test_area_inventory_reports_assignment_and_control_counts():
    office = DeviceRecord(
        id="0fc588a5-2fa1-4525-be67-d87fee017530",
        names={"Office"}, area="Office",
        capabilities={"kasa.local", "power.switch"},
    )
    lamp = DeviceRecord(
        id="lamp-2", names={"Lamp"}, area="Office",
        capabilities={"kasa.local", "power.switch"},
    )
    sensor = DeviceRecord(id="sensor-1", names={"Sensor"})
    inventory = build_area_inventory([office, lamp, sensor])
    assert inventory.area_count == 1
    assert inventory.assigned_devices == 2
    assert inventory.unassigned_devices == 1
    area = inventory.areas[0]
    assert area.name == "Office"
    assert area.device_count == 2
    assert area.devices_with_logical_controls == 2
    assert area.devices_with_reviewed_control == 1
    assert [item.device_name for item in area.devices] == ["Lamp", "Office"]


def test_areas_rest_surface_is_read_only(monkeypatch):
    async def list_devices():
        return [DeviceRecord(id="d1", names={"Lamp"}, area="Office")]
    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    with TestClient(app) as client:
        response = client.get("/areas")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    assert response.json()["areas"][0]["name"] == "Office"
    assert set(schema["paths"]["/areas"]) == {"get"}

def test_operator_area_assignment_requires_session_csrf_but_not_control_broker(monkeypatch):
    calls = []

    async def set_area(device_id, area):
        calls.append((device_id, area))
        return DeviceRecord(id=device_id, names={"Desk Lamp"}, area=str(area or "").strip() or None)

    monkeypatch.setattr(app_module.registry, "set_area", set_area)
    with TestClient(app, base_url="https://iot.test") as client:
        blocked = client.put("/operator/devices/device-1/area", json={"area": "Office"})
    assert blocked.status_code == 403
    assert calls == []

    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.put(
            "/operator/devices/device-1/area",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={"area": "  Office  "},
        )
    assert response.status_code == 200
    assert response.json()["area"] == "Office"
    assert calls == [("device-1", "  Office  ")]


async def _discoverer(sources, timeout, trigger):
    return {}


def test_mcp_areas_tool_is_read_only():
    server = create_mcp_server(DeviceRegistry(), _discoverer, LiveStateStore())
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}
    assert "areas" in names
    assert "set_area" not in names
    assert "assign_area" not in names
    assert "update_device_area" not in names


def test_area_name_validation_rejects_control_characters():
    registry = DeviceRegistry()
    device = asyncio.run(registry.ingest(Observation(
        source=DiscoverySource.NEIGHBOR,
        names={"Lamp"}, ip_addresses={"192.168.1.70"},
    )))
    try:
        asyncio.run(registry.set_area(device.id, "Office\nBasement"))
    except ValueError as exc:
        assert "control characters" in str(exc)
    else:
        raise AssertionError("control-character area must be rejected")


def test_dashboard_area_ui_uses_operator_metadata_route_not_raw_control():
    with TestClient(app) as client:
        index = client.get("/static/index.html").text
        script = client.get("/static/app.js").text
        operator_script = client.get("/static/operator.js").text
        styles = client.get("/static/styles.css").text
    assert 'id="areaCards"' in index
    assert 'id="areaCount"' in index
    assert 'id="unassignedAreaCount"' in index
    assert 'fetch("/areas")' in script
    assert "renderAreas" in script
    assert 'state.filter.startsWith("area:")' in script
    assert 'state.filter === "area_unassigned"' in script
    assert "saveDeviceAreaButton" in script
    assert "setDeviceArea" in script
    assert "/operator/devices/${encodeURIComponent(deviceId)}/area" in operator_script
    assert "requireOperatorSessionContext" in operator_script
    area_block = operator_script.split("async function setOperatorDeviceArea", 1)[1].split("window.iotOperator", 1)[0]
    assert "operator_control_broker_enabled" not in area_block
    assert "/control-grant" not in area_block
    assert "X-Control-Grant" not in area_block
    assert "area-grid" in styles


def test_admin_override_omitting_area_preserves_existing_area(monkeypatch):
    captured = {}
    existing = DeviceRecord(id="device-1", names={"Desk Lamp"}, area="Office")

    async def list_devices():
        return [existing]

    async def set_override(device_id, **kwargs):
        captured.update(kwargs)
        return DeviceRecord(id=device_id, names={"Desk Lamp"}, area=kwargs.get("area"))

    class Allowed:
        allowed = True
        reason = "allowed"

    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module.registry, "set_override", set_override)
    monkeypatch.setattr(app_module, "authorize", lambda scope, authorization: Allowed())
    with TestClient(app) as client:
        response = client.put("/devices/device-1/override", json={"name": "Reading Lamp"})
    assert response.status_code == 200
    assert captured["area"] == "Office"


def test_operator_area_request_rejects_overlong_value_before_registry_write(monkeypatch):
    calls = []

    async def set_area(device_id, area):
        calls.append((device_id, area))
        return DeviceRecord(id=device_id, area=area)

    monkeypatch.setattr(app_module.registry, "set_area", set_area)
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.put(
            "/operator/devices/device-1/area",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={"area": "x" * 81},
        )
    assert response.status_code == 422
    assert calls == []
