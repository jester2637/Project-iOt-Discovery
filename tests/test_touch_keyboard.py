from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_touch_dashboard_has_keyboard_fallback():
    with TestClient(app, base_url="https://iot.test") as client:
        page = client.get("/touch")
        assert page.status_code == 200
        assert 'id="keyboardButton"' in page.text
        script = client.get("/static/touch.js")
        assert 'keyboardAction("show")' in script.text
        assert 'keyboardAction("hide")' in script.text
        assert 'keyboardAction("toggle")' in script.text


def test_touch_keyboard_rejects_non_loopback_clients():
    with TestClient(app, base_url="https://iot.test") as client:
        response = client.post("/touch/keyboard/show")
        assert response.status_code == 403
        assert response.json()["detail"] == "Touchscreen keyboard is local-only"


def test_touch_keyboard_rejects_unknown_action():
    with TestClient(app, client=("127.0.0.1", 50000), base_url="https://iot.test") as client:
        response = client.post("/touch/keyboard/dance")
        assert response.status_code == 400
