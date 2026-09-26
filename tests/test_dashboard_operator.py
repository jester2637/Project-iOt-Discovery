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


def test_operator_browser_module_uses_only_operator_session_endpoints():
    with TestClient(app) as client:
        script = client.get("/static/operator.js")
    assert script.status_code == 200
    assert 'fetch("/security-policy"' in script.text
    assert 'fetch("/operator/session"' in script.text
    assert 'fetch("/operator/pair"' in script.text
    assert 'fetch("/operator/logout"' in script.text
    assert 'location.protocol === "https:"' in script.text
    assert 'sessionStorage.setItem(operatorCsrfKey' in script.text

def test_operator_browser_module_does_not_expose_control_authority():
    with TestClient(app) as client:
        script = client.get("/static/operator.js")
    forbidden = (
        "/control-grant",
        "/execute",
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
