import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.ford_lightning import LightningService, SAMPLE_INFO, sample_telemetry, normalize_telemetry
from iot_discovery.vehicle_mcp import create_vehicle_mcp_server, energy_snapshot, read_vehicle_token

TOKEN = "token_for_testing_only_" + "x" * 32


def test_minimization_and_freshness():
    vehicle = normalize_telemetry(sample_telemetry())
    snap = {"state": "ok", "freshness": "fresh", "vehicle": vehicle, "sample": False}
    result = energy_snapshot(snap)
    assert result["current_energy_data"]
    assert result["estimated_range_mi"] == 231
    assert result["battery_percent"] == 78
    for key in ("location", "locks", "info", "vin_suffix", "metric_names"):
        assert key not in result
    assert "35.0" not in json.dumps(result)
    for changes in ({"state": "stale"}, {"freshness": "unknown"}, {"sample": True}):
        assert not energy_snapshot({**snap, **changes})["current_energy_data"]


def test_only_read_only_energy_tool():
    server = create_vehicle_mcp_server(lambda: {})
    assert {tool.name for tool in asyncio.run(server.list_tools())} == {"get_lightning_energy_status"}


@pytest.fixture
def enabled(tmp_path, monkeypatch):
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    path = tmp_path / "token"
    path.write_text(TOKEN)
    path.chmod(0o600)
    monkeypatch.setenv("IOT_DISCOVERY_VEHICLE_MCP_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_VEHICLE_MCP_TOKEN_FILE", str(path))
    monkeypatch.setattr(app_module, "FORD_LIGHTNING_ENABLED", True)
    monkeypatch.setattr(app_module, "FORD_LIGHTNING_SAMPLE", True)
    monkeypatch.setattr(app_module, "AUTO_DISCOVERY", False)
    monkeypatch.setattr(app_module, "KASA_METADATA_RECONCILE", False)
    monkeypatch.setattr(app_module, "LIVE_STATE_AUTO_REFRESH", False)
    service = LightningService(tmp_path)
    service.use_sample(normalize_telemetry(sample_telemetry()), dict(SAMPLE_INFO))
    monkeypatch.setattr(app_module, "lightning", service)
    return path


def test_token_permissions_and_rotation(enabled):
    assert read_vehicle_token() == TOKEN.encode()
    enabled.chmod(0o644)
    assert read_vehicle_token() is None
    enabled.chmod(0o600)
    enabled.unlink()
    assert read_vehicle_token() is None


def rpc(client, method, args=None, authenticated=True):
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
               "MCP-Protocol-Version": "2025-11-25"}
    if authenticated:
        headers["Authorization"] = "Bearer " + TOKEN
    return client.post("/vehicle-mcp/", headers=headers,
                       json={"jsonrpc": "2.0", "id": 1, "method": method, "params": args or {}})


def test_vehicle_mcp_authentication_and_real_tool_call(enabled, monkeypatch):
    with TestClient(app_module.app, base_url="https://testserver") as client:
        denied = rpc(client, "tools/list", authenticated=False)
        assert denied.status_code == 401
        assert "no-store" in denied.headers["cache-control"]
        listed = rpc(client, "tools/list")
        assert listed.status_code == 200, listed.text
        assert "get_lightning_energy_status" in listed.text
        answer = rpc(client, "tools/call", {"name": "get_lightning_energy_status", "arguments": {}})
        assert answer.status_code == 200, answer.text
        assert '"estimated_range_mi"' in answer.text
        assert not any(s in answer.text for s in ("vin_suffix", "location", "doorLockStatus", TOKEN))
        assert "no-store" in answer.headers["cache-control"]
        monkeypatch.setenv("IOT_DISCOVERY_VEHICLE_MCP_ENABLED", "0")
        assert rpc(client, "tools/list").status_code == 503


def test_plaintext_remote_mcp_denied(enabled):
    with TestClient(app_module.app, base_url="http://testserver") as client:
        assert rpc(client, "tools/list").status_code == 403


def test_touchscreen_has_same_read_only_lightning_view():
    static = Path(__file__).resolve().parents[1] / "src" / "iot_discovery" / "static"
    touch = (static / "touch.html").read_text()
    assert 'data-view-target="lightning"' in touch and 'id="lightningBody"' in touch
    assert '/static/lightning.js' in touch and '/static/lightning.css' in touch
    assert 'id="exitDashboardButton"' in touch and 'id="keyboardButton"' in touch
