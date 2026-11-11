import pytest
from fastapi.testclient import TestClient

from iot_discovery import app as app_module

from iot_discovery.app import app


def test_dashboard_is_served():
    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "Project <span>iOt</span> Discovery" in response.text
        assert "/static/app.js" in response.text


def test_websocket_starts_with_snapshot():
    with TestClient(app) as client:
        with client.websocket_connect("/ws/events") as socket:
            payload = socket.receive_json()
            assert payload["type"] == "snapshot"
            assert "stats" in payload["payload"]
            assert "devices" in payload["payload"]


@pytest.mark.parametrize('enabled', [False, True])
def test_health_advertises_live_events(monkeypatch, enabled):
    # Start without discovery workers; exercise both advertised configurations
    # without sending real discovery traffic from this endpoint test.
    monkeypatch.setattr(app_module, 'AUTO_DISCOVERY', False)
    with TestClient(app) as client:
        monkeypatch.setattr(app_module, 'AUTO_DISCOVERY', enabled)
        payload = client.get('/health').json()
        assert payload['live_events'] == '/ws/events'
        assert payload['auto_discovery'] is enabled
