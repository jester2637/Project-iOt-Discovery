from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_touch_dashboard_route_and_assets():
    with TestClient(app, base_url="https://iot.test") as client:
        page = client.get("/touch")
        assert page.status_code == 200
        assert 'id="touchApp"' in page.text
        assert 'data-view-target="controls"' in page.text
        assert 'data-view-target="devices"' in page.text
        assert 'data-view-target="system"' in page.text
        assert 'id="operatorDialog"' in page.text
        assert '/static/touch.css' in page.text
        assert '/static/touch.js' in page.text

        stylesheet = client.get("/static/touch.css")
        script = client.get("/static/touch.js")
        assert stylesheet.status_code == 200
        assert script.status_code == 200
        assert ".touch-shell" in stylesheet.text
        assert 'getJson("/health")' in script.text
        assert 'getJson("/control-inventory")' in script.text
        assert 'getJson("/live-state")' in script.text
        assert 'window.iotOperator.quickControl' in script.text


def test_touch_dashboard_keeps_operator_pairing_boundary():
    with TestClient(app, base_url="https://iot.test") as client:
        page = client.get("/touch")
        assert page.status_code == 200
        assert 'id="operatorPairingToken"' in page.text
        assert 'id="operatorPairButton"' in page.text
        assert "same short-lived operator session" in page.text
