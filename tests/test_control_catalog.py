import asyncio

from fastapi.testclient import TestClient

from iot_discovery import app as app_module, command_planners
from iot_discovery.app import app
from iot_discovery.command_planners import CommandPlannerOperationSpec, CommandPlannerSpec
from iot_discovery.control_catalog import build_device_control_catalog
from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.models import DeviceRecord
from iot_discovery.registry import DeviceRegistry


LAUNDRY_ID = "2c568630-b1a6-4efb-9b57-15aa91ee4065"


def laundry_device() -> DeviceRecord:
    return DeviceRecord(
        id=LAUNDRY_ID,
        names={"Laundry Room Dimmer"},
        model="KS230",
        capabilities={"kasa.local", "kasa.dimmer", "power.switch"},
    )


def test_kasa_dimmer_catalog_exposes_power_and_brightness_without_generic_execution(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", raising=False)
    catalog = build_device_control_catalog(laundry_device())
    by_operation = {item.operation: item for item in catalog.operations}
    assert set(by_operation) == {"power.set", "light.set_brightness"}
    assert catalog.domains == ["lighting", "power"]
    brightness = by_operation["light.set_brightness"]
    assert brightness.label == "Brightness"
    assert brightness.control_type == "slider"
    assert brightness.state_key == "light.brightness"
    assert brightness.parameters[0].minimum == 0
    assert brightness.parameters[0].maximum == 100
    assert brightness.executor_implemented is True
    assert brightness.executor_enabled is False
    assert brightness.reviewed_profile_ids == ["laundry-brightness-roundtrip"]
    assert brightness.reviewed_for_physical_execution is True
    assert brightness.generic_execution_exposed is False

    power = by_operation["power.set"]
    assert power.label == "Power"
    assert power.control_type == "toggle"
    assert power.reviewed_for_physical_execution is False
    assert catalog.reviewed_profile_count == 1
    assert catalog.physical_execution_requires_reviewed_profile is True
    assert catalog.generic_execution_exposed is False


def test_upnp_catalog_is_descriptive_and_has_no_reviewed_physical_profile():
    device = DeviceRecord(
        id="tv-1", names={"Living Room TV"},
        capabilities={"media.upnp_renderer"},
    )
    catalog = build_device_control_catalog(device)
    operations = {item.operation for item in catalog.operations}
    assert operations == {"media.set_volume", "media.play", "media.pause", "media.stop"}
    assert catalog.domains == ["media"]
    assert all(item.executor_implemented for item in catalog.operations)
    assert all(item.executor_enabled for item in catalog.operations)
    assert all(item.reviewed_for_physical_execution is False for item in catalog.operations)
    assert all(item.generic_execution_exposed is False for item in catalog.operations)


def test_unsupported_device_has_empty_control_catalog():
    catalog = build_device_control_catalog(DeviceRecord(id="sensor-1", names={"Sensor"}))
    assert catalog.operations == []
    assert catalog.domains == []
    assert catalog.reviewed_profile_count == 0


def test_rest_control_catalog_is_read_only(monkeypatch):
    device = laundry_device()

    async def list_devices():
        return [device]

    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    with TestClient(app) as client:
        response = client.get(f"/devices/{LAUNDRY_ID}/control-catalog")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    payload = response.json()
    assert payload["device_id"] == LAUNDRY_ID
    assert payload["generic_execution_exposed"] is False
    methods = schema["paths"]["/devices/{device_id}/control-catalog"]
    assert set(methods) == {"get"}


async def _discoverer(sources, timeout, trigger):
    return {}


def test_mcp_exposes_catalog_as_read_only_tool():
    server = create_mcp_server(DeviceRegistry(), _discoverer, LiveStateStore())
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}
    assert "get_device_control_catalog" in names
    assert "execute_device_control" not in names
    assert "set_device_control" not in names
    assert "generic_control" not in names


def test_dashboard_uses_control_catalog_without_generic_execution_route():
    with TestClient(app) as client:
        app_script = client.get("/static/app.js").text
        styles = client.get("/static/styles.css").text
    assert "/control-catalog" in app_script
    assert "renderDeviceControlCatalog" in app_script
    assert "controlCatalogOptions" in app_script
    assert "plannerOperations = controlCatalog?.operations || []" in app_script
    assert "Reviewed physical profile" in app_script
    assert "Plan only" in app_script
    assert '<option value="media.set_volume">' not in app_script
    assert '<option value="power.set">' not in app_script
    assert "/devices/${encodeURIComponent(id)}/execute" not in app_script
    assert "control-catalog-grid" in styles


def test_mutating_planner_is_not_advertised_as_dry_run_control(monkeypatch):
    spec = CommandPlannerSpec(
        adapter_id="unsafe", protocol="unsafe",
        operations=(CommandPlannerOperationSpec(
            operation="power.set", required_capabilities=frozenset({"power.switch"})
        ),),
        module="iot_discovery.command_planners", callable_name="_plan_kasa",
        mutating=True,
    )
    monkeypatch.setattr(command_planners, "_COMMAND_PLANNERS", {"unsafe": spec})
    device = DeviceRecord(id="unsafe-device", capabilities={"power.switch"})
    assert command_planners.device_command_operation_catalog(device) == []
    assert build_device_control_catalog(device).operations == []
