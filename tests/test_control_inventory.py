import asyncio

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_catalog import build_fleet_control_inventory
from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.models import DeviceRecord
from iot_discovery.registry import DeviceRegistry


LAUNDRY_ID = "2c568630-b1a6-4efb-9b57-15aa91ee4065"
OFFICE_ID = "0fc588a5-2fa1-4525-be67-d87fee017530"


def sample_devices():
    return [
        DeviceRecord(
            id=LAUNDRY_ID, names={"Laundry Room Dimmer"},
            capabilities={"kasa.local", "kasa.dimmer", "power.switch"},
        ),
        DeviceRecord(
            id=OFFICE_ID, names={"Office"},
            capabilities={"kasa.local", "power.switch"},
        ),
        DeviceRecord(id="sensor-1", names={"Sensor"}),
    ]


def test_fleet_inventory_counts_logical_and_reviewed_controls():
    inventory = build_fleet_control_inventory(sample_devices())
    assert inventory.total_devices == 3
    assert inventory.devices_with_logical_controls == 2
    assert inventory.devices_with_reviewed_control == 2
    assert inventory.logical_operation_count == 3
    assert inventory.reviewed_operation_count == 2
    assert inventory.domain_counts == {"lighting": 1, "power": 2}
    by_id = {item.device_id: item for item in inventory.devices}
    assert by_id[LAUNDRY_ID].operations == ["light.set_brightness", "power.set"]
    assert by_id[LAUNDRY_ID].reviewed_operations == ["light.set_brightness"]
    assert by_id[OFFICE_ID].reviewed_operations == ["power.set"]


def test_control_inventory_rest_surface_is_get_only(monkeypatch):
    async def list_devices():
        return sample_devices()

    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    with TestClient(app) as client:
        response = client.get("/control-inventory")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    assert response.json()["devices_with_logical_controls"] == 2
    assert set(schema["paths"]["/control-inventory"]) == {"get"}


async def _discoverer(sources, timeout, trigger):
    return {}


def test_mcp_exposes_read_only_control_inventory():
    server = create_mcp_server(DeviceRegistry(), _discoverer, LiveStateStore())
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}
    assert "control_inventory" in names
    assert "execute_control_inventory" not in names
    assert "set_control_inventory" not in names


def test_dashboard_consumes_fleet_control_inventory():
    with TestClient(app) as client:
        script = client.get("/static/app.js").text
        page = client.get("/").text
    assert 'fetch("/control-inventory")' in script
    assert 'data-filter="logical_control"' in page
    assert 'data-filter="reviewed_control"' in page
    assert 'id="logicalControlCount"' in page
    assert 'id="reviewedControlCount"' in page
    assert 'state.filter === "logical_control"' in script
    assert 'state.filter === "reviewed_control"' in script
