from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_dashboard_surfaces_vendor_neutral_live_state():
    with TestClient(app) as client:
        script = client.get("/static/app.js")
        styles = client.get("/static/styles.css")
    assert script.status_code == 200
    assert styles.status_code == 200
    assert "/live-state" in script.text
    assert "Normalized live state" in script.text
    assert "renderNormalizedLiveState" in script.text
    assert "state.updated" in script.text
    assert "power.on" in script.text
    assert "light.brightness" in script.text
    assert "live-state-grid" in styles.text
