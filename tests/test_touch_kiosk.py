from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_touch_exit_is_exposed_in_dashboard():
    with TestClient(app, base_url="https://iot.test") as client:
        page = client.get("/touch")
        assert page.status_code == 200
        assert 'id="exitDashboardButton"' in page.text
        assert 'id="exitDashboardDialog"' in page.text
        assert 'id="confirmExitButton"' in page.text


def test_touch_exit_rejects_non_loopback_clients():
    with TestClient(app, base_url="https://iot.test") as client:
        response = client.post("/touch/exit")
        assert response.status_code == 403
        assert response.json()["detail"] == "Touchscreen exit is local-only"
