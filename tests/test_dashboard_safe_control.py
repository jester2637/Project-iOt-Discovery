from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_dashboard_surfaces_safe_control_plan_and_confirmed_operator_execution_surface():
    with TestClient(app) as client:
        script = client.get("/static/app.js")
    assert script.status_code == 200
    assert 'fetch("/control-session-profiles")' in script.text
    assert '/control-session-profiles/${encodeURIComponent(safeProfile.profile_id)}/plan' in script.text
    assert "Plan safe-control session" in script.text
    assert "Recovery sequence" in script.text
    assert "Current activation blockers" in script.text
    assert "Prepare & execute target" in script.text
    assert "window.confirm(operatorConfirmationMessage(prepared))" in script.text
    assert "Control credentials and internal grants never enter the browser." in script.text


def test_dashboard_does_not_expose_raw_control_credentials_or_device_execution():
    with TestClient(app) as client:
        script = client.get("/static/app.js")
    assert "/control-grant" not in script.text
    assert "X-IOT-Operator-Confirmation" not in script.text
    assert "X-Control-Grant" not in script.text
    assert "Authorization" not in script.text
    assert "control_token" not in script.text
