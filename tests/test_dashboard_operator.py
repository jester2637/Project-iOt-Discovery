from fastapi.testclient import TestClient

from iot_discovery.app import app


def test_dashboard_includes_operator_pairing_surface():
    with TestClient(app) as client:
        page = client.get("/")
    assert page.status_code == 200
    assert 'id="operatorState"' in page.text
    assert 'id="operatorDialog"' in page.text
    assert 'id="operatorPairingToken"' in page.text
    assert 'src="/static/operator.js"' in page.text
    assert "Pairing never exposes the appliance control credential" in page.text


def test_operator_browser_module_uses_session_and_operator_broker_endpoints():
    with TestClient(app) as client:
        script = client.get("/static/operator.js")
    assert script.status_code == 200
    assert 'fetch("/security-policy"' in script.text
    assert 'fetch("/operator/session"' in script.text
    assert 'fetch("/operator/pair"' in script.text
    assert 'fetch("/operator/logout"' in script.text
    assert 'location.protocol === "https:"' in script.text
    assert 'sessionStorage.setItem(operatorCsrfKey' in script.text
    assert '/operator/control-session-profiles/' in script.text
    assert 'prepareOperatorSafeControl' in script.text
    assert 'executePreparedOperatorSafeControl' in script.text
    assert 'X-IOT-Operator-Confirmation' in script.text

def test_operator_browser_module_does_not_expose_raw_control_authority():
    with TestClient(app) as client:
        script = client.get("/static/operator.js")
    forbidden = (
        "/control-grant",
        "/devices/${encodeURIComponent(deviceId)}/execute",
        "X-Control-Grant",
        "Authorization",
        "control_token",
        "localStorage",
    )
    for value in forbidden:
        assert value not in script.text
    assert 'const operatorCsrfKey = "iot_operator_csrf"' in script.text
    assert 'sessionStorage.setItem(operatorCsrfKey' in script.text
    assert 'sessionStorage.removeItem(operatorCsrfKey' in script.text
    assert 'body: JSON.stringify({token})' in script.text
    assert "sessionStorage.setItem(operatorCsrfKey, token" not in script.text


def test_dashboard_requires_plan_prepare_and_human_confirmation_for_operator_control():
    with TestClient(app) as client:
        script = client.get("/static/app.js").text
    assert 'id="executeSafeControlButton"' in script
    assert 'operator.prepareSafeControl' in script
    assert 'window.confirm(operatorConfirmationMessage(prepared))' in script
    assert 'operator.executeSafeControl' in script
    assert 'Successful actions remain at the requested target.' in script
    assert '/control-grant' not in script
    assert 'X-Control-Grant' not in script
