import time

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.operator_sessions import OperatorSessionStatus


def authenticated_operator(*args, **kwargs):
    return OperatorSessionStatus(
        authenticated=True,
        expires_at="2099-01-01T00:00:00Z",
        csrf_required=True,
        reason="Operator session accepted.",
    )


def test_operator_readiness_requires_authenticated_operator(monkeypatch):
    with TestClient(app, base_url="https://iot.test") as client:
        response = client.get(
            "/operator/control-session-profiles/office-power-roundtrip/readiness"
        )
    assert response.status_code == 403


def test_operator_readiness_is_read_only_and_defaults_closed(monkeypatch):
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", raising=False)
    with TestClient(app, base_url="https://iot.test") as client:
        response = client.get(
            "/operator/control-session-profiles/office-power-roundtrip/readiness"
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["profile_id"] == "office-power-roundtrip"
    assert payload["policy_ready"] is False
    assert payload["broker_enabled"] is False
    assert "control_token_configured" not in payload
    assert "control_credential_configured" in payload
    assert payload["operator_control_lease_configured"] is False
    assert payload["operator_control_lease_active"] is False
    assert payload["operator_control_lease_remaining_seconds"] == 0
    assert payload["mutation_performed"] is False


def test_dashboard_combines_readiness_with_confirmed_operator_execution():
    with TestClient(app) as client:
        app_script = client.get("/static/app.js").text
        operator_script = client.get("/static/operator.js").text
    assert "/operator/control-session-profiles/${encodeURIComponent(profileId)}/readiness" in app_script
    assert "window.iotOperatorStatus = operatorStatusSnapshot" in operator_script
    assert "csrf_present: Boolean(storedOperatorCsrf())" in operator_script
    assert "prepareOperatorSafeControl" in operator_script
    assert "executePreparedOperatorSafeControl" in operator_script
    assert 'headers["X-IOT-Operator-Confirmation"] = confirmation' in operator_script
    assert 'window.confirm(operatorConfirmationMessage(prepared))' in app_script
    assert 'operatorLeaseCountdown' in app_script
    assert 'operator_control_lease_active' in app_script
    assert 'The root control lease has expired' in app_script
    assert 'Prepare safety window' in app_script
    assert 'operator_control_lease_action_window_ready' in app_script
    for value in ("/control-grant", "X-Control-Grant", 'headers: {"Authorization"', "control_token"):
        assert value not in app_script
        assert value not in operator_script
    assert "/devices/${encodeURIComponent(deviceId)}/execute" not in operator_script


def test_operator_readiness_reports_short_lease_prepare_window_closed(monkeypatch):
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES", "office-power-roundtrip")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "server-side-secret")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "kasa-local")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "power.set")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", "0fc588a5-2fa1-4525-be67-d87fee017530")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS", "900")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", str(time.time() + 10))
    with TestClient(app, base_url="https://iot.test") as client:
        payload = client.get(
            "/operator/control-session-profiles/office-power-roundtrip/readiness"
        ).json()
    assert payload["operator_control_lease_active"] is True
    assert payload["operator_control_lease_action_window_ready"] is False
    assert payload["operator_control_minimum_action_lease_seconds"] >= 15
    assert payload["policy_ready"] is False
    assert any("at least" in reason.lower() for reason in payload["reasons"])


def test_operator_readiness_openapi_is_get_only_and_has_no_csrf_or_grant_header():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
    path = "/operator/control-session-profiles/{profile_id}/readiness"
    methods = schema["paths"][path]
    assert set(methods) == {"get"}
    text = str(methods)
    assert "X-IOT-Operator-CSRF" not in text
    assert "X-Control-Grant" not in text
    assert "Authorization" not in text


def test_laundry_readiness_requires_recovery_operation_scope(monkeypatch):
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES", "laundry-brightness-roundtrip")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "server-side-secret")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "kasa-local")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "light.set_brightness")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", "2c568630-b1a6-4efb-9b57-15aa91ee4065")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS", "900")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", "4102444800")
    with TestClient(app, base_url="https://iot.test") as client:
        blocked = client.get(
            "/operator/control-session-profiles/laundry-brightness-roundtrip/readiness"
        ).json()
        monkeypatch.setenv(
            "IOT_DISCOVERY_CONTROL_OPERATIONS", "light.set_brightness,power.set"
        )
        ready = client.get(
            "/operator/control-session-profiles/laundry-brightness-roundtrip/readiness"
        ).json()
    assert blocked["required_operations"] == ["light.set_brightness", "power.set"]
    assert blocked["recovery_scope_ready"] is False
    assert blocked["policy_ready"] is False
    assert ready["recovery_scope_ready"] is True
    assert ready["provider_executor_enabled"] is True
    assert ready["operator_control_lease_active"] is True
    assert ready["operator_control_lease_remaining_seconds"] > 0
    assert ready["policy_ready"] is True
