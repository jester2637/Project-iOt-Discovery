from fastapi.testclient import TestClient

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


def test_health_advertises_live_events():
    with TestClient(app) as client:
        payload = client.get("/health").json()
        assert payload["live_events"] == "/ws/events"
        assert payload["auto_discovery"] is True
