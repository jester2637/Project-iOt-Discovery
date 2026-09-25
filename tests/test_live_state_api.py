from fastapi.testclient import TestClient

from iot_discovery.app import app


client = TestClient(app)


def test_live_state_routes_are_read_only_and_exposed():
    schema = client.get("/openapi.json").json()
    assert "/live-state" in schema["paths"]
    assert set(schema["paths"]["/live-state"]) == {"get"}
    assert "/live-state/stats" in schema["paths"]
    assert set(schema["paths"]["/live-state/stats"]) == {"get"}
    assert "/devices/{device_id}/live-state" in schema["paths"]
    assert set(schema["paths"]["/devices/{device_id}/live-state"]) == {"get"}


def test_health_reports_live_state_configuration():
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["live_state_auto_refresh"] is True
    assert payload["live_state_refresh_interval_seconds"] >= 30
    assert payload["live_state_stale_after_seconds"] >= 90
    assert set(payload["live_state"]) == {"devices", "fields", "fresh_fields", "stale_fields"}
