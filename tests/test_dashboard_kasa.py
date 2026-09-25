from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_dashboard_surfaces_kasa_read_state_readiness():
    with TestClient(app) as client:
        script = client.get("/static/app.js")
    assert script.status_code == 200
    assert "/kasa-credential-status" in script.text
    assert "/kasa-state" in script.text
    assert "Kasa read-state readiness" in script.text
    assert "Read Kasa state" in script.text
    assert "Credentials not configured. Use the appliance credential installer when ready." in script.text
    assert "renderKasaState" in script.text
    assert "kasa-state-grid" in script.text
    assert "Brightness" in script.text
    assert "Alias" in script.text
