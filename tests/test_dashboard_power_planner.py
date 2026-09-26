from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_dashboard_uses_catalog_for_dry_run_power_and_brightness_planning():
    with TestClient(app) as client:
        script = client.get("/static/app.js")
    assert script.status_code == 200
    assert "/control-catalog" in script.text
    assert "controlCatalogOptions" in script.text
    assert "plannerOperations.length" in script.text
    assert 'parameters = {on:' in script.text
    assert 'parameters = {brightness:' in script.text
    assert "hasUpnpAv || hasKasa" not in script.text
    assert "dry-run only" in script.text
