from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_dashboard_surfaces_identity_candidates():
    with TestClient(app) as client:
        html = client.get("/")
        script = client.get("/static/app.js")
    assert html.status_code == 200
    assert script.status_code == 200
    assert 'id="candidateCount"' in html.text
    assert "/identity-candidates" in script.text
    assert "Possible identity matches" in script.text
