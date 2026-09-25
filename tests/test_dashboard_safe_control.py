from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_dashboard_surfaces_safe_control_planning_without_execution_surface():
    with TestClient(app) as client:
        script = client.get("/static/app.js")
    assert script.status_code == 200
    assert 'fetch("/control-session-profiles")' in script.text
    assert '/control-session-profiles/${encodeURIComponent(safeProfile.profile_id)}/plan' in script.text
    assert "Plan safe-control session" in script.text
    assert "Recovery sequence" in script.text
    assert "Current activation blockers" in script.text
    assert "Browser planning only" in script.text


def test_dashboard_does_not_expose_control_credentials_or_mutation_execution():
    with TestClient(app) as client:
        script = client.get("/static/app.js")
    assert "/control-grant" not in script.text
    assert "/execute" not in script.text
    assert "X-Control-Grant" not in script.text
    assert "Authorization" not in script.text
    assert "control_token" not in script.text
