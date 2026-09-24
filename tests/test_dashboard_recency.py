from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_dashboard_surfaces_observation_recency():
    with TestClient(app) as client:
        html = client.get("/")
        script = client.get("/static/app.js")
    assert html.status_code == 200
    assert script.status_code == 200
    assert "Last seen" in html.text
    assert "Observation recency" in script.text
    assert "function recencyState" in script.text
    assert 'label: "Recent"' in script.text
    assert 'label: "Aging"' in script.text
    assert 'label: "Stale"' in script.text
