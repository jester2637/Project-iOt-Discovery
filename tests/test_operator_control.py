import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_sessions import safe_control_profile
from iot_discovery.live_state import LiveStateStore
from iot_discovery.models import DeviceRecord
from iot_discovery.operator_control import (
    broker_control_authorization,
    current_operator_control_policy,
    evaluate_operator_control_authorization,
)
from iot_discovery.operator_sessions import OperatorSessionStatus


def office_device() -> DeviceRecord:
    profile = safe_control_profile("office-power-roundtrip")
    return DeviceRecord(
        id=profile.device_id, names={"Office"},
        ip_addresses={profile.expected_ip}, mac_addresses={profile.expected_mac},
        capabilities={"kasa.local", "power.switch"}, model="HS200",
        device_type="smart_switch", category="smart_home",
    )


def configure_office_control(monkeypatch):
    profile = safe_control_profile("office-power-roundtrip")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES", profile.profile_id)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "server-side-secret")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", profile.adapter_id)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", profile.operation)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", profile.device_id)
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    return profile


def authenticated_operator(*args, **kwargs):
    return OperatorSessionStatus(
        authenticated=True,
        expires_at="2099-01-01T00:00:00Z",
        csrf_required=True,
        reason="Operator session accepted.",
    )


async def live_snapshot(device_id: str, value: bool):
    store = LiveStateStore()
    await store.update(
        device_id, "kasa-local", {"power.on": value},
        stale_after_seconds=300,
        observed_at=datetime.now(timezone.utc),
    )
    return await store.get(device_id)


def test_operator_control_policy_defaults_closed(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", raising=False)
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES", raising=False)
    policy = current_operator_control_policy()
    assert policy.enabled is False
    assert policy.allowed_profiles == set()


def test_operator_control_requires_every_existing_control_boundary(monkeypatch):
    profile = configure_office_control(monkeypatch)
    decision = evaluate_operator_control_authorization(profile.profile_id)
    assert decision.allowed is True
    assert decision.control_token_configured is True
    assert decision.global_control_enabled is True
    assert decision.device_scope_allowed is True
    assert decision.adapter_scope_allowed is True
    assert decision.operation_scope_allowed is True

    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "0")
    assert evaluate_operator_control_authorization(profile.profile_id).allowed is False


def test_operator_control_unknown_or_unlisted_profile_fails_closed(monkeypatch):
    configure_office_control(monkeypatch)
    unknown = evaluate_operator_control_authorization("not-registered")
    assert unknown.allowed is False
    assert unknown.profile_registered is False
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES", "laundry-brightness-roundtrip")
    office = evaluate_operator_control_authorization("office-power-roundtrip")
    assert office.allowed is False
    assert office.profile_allowed is False


def test_recovery_operation_requires_existing_global_scope(monkeypatch):
    profile = safe_control_profile("laundry-brightness-roundtrip")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES", profile.profile_id)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "server-side-secret")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", profile.adapter_id)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "light.set_brightness")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", profile.device_id)
    with pytest.raises(PermissionError, match="power.set"):
        broker_control_authorization(profile, "power.set")
    monkeypatch.setenv(
        "IOT_DISCOVERY_CONTROL_OPERATIONS", "light.set_brightness,power.set"
    )
    authorization = broker_control_authorization(profile, "power.set")
    assert authorization.allowed is True
    assert authorization.operation == "power.set"


def test_operator_route_requires_authenticated_session_and_csrf(monkeypatch):
    configure_office_control(monkeypatch)
    with TestClient(app, base_url="https://iot.test") as client:
        response = client.post(
            "/operator/control-session-profiles/office-power-roundtrip/execute",
            headers={"X-IOT-Operator-CSRF": "not-valid"},
        )
    assert response.status_code == 403


def test_operator_route_defaults_denied_before_device_io(monkeypatch):
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    monkeypatch.setattr(
        app_module.registry, "list_devices",
        lambda: (_ for _ in ()).throw(AssertionError("device I/O must not start")),
    )
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", raising=False)
    with TestClient(app, base_url="https://iot.test") as client:
        response = client.post(
            "/operator/control-session-profiles/office-power-roundtrip/execute",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
    assert response.status_code == 403
    assert "disabled by default" in response.text


class FakeExecutionResult:
    executed = True

    def model_dump(self, mode="json"):
        return {"executed": True, "adapter_id": "kasa-local", "operation": "power.set"}


def test_operator_route_executes_registered_profile_without_exposing_grant(monkeypatch):
    profile = configure_office_control(monkeypatch)
    device = office_device()
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)

    async def list_devices():
        return [device]

    values = [True, False]

    async def fresh_state(target, provider_id):
        value = values.pop(0)
        live = await live_snapshot(target.id, value)
        return SimpleNamespace(normalized_values={"power.on": value}), live

    async def execute(*args, **kwargs):
        return FakeExecutionResult()

    audits = []
    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "_fresh_safe_control_state", fresh_state)
    monkeypatch.setattr(app_module, "execute_control_command", execute)
    monkeypatch.setattr(app_module.STORE, "save_control_audit", lambda **row: audits.append(row) or 1)
    app_module.control_grants.clear()

    with TestClient(app, base_url="https://iot.test") as client:
        response = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/execute",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["executed"] is True
    assert payload["verified"] is True
    assert payload["value"] is False
    assert "grant" not in json.dumps(payload).lower()
    assert app_module.control_grants.active_count() == 0
    assert [row["outcome"] for row in audits] == ["operator_grant_issued", "operator_success"]


def test_operator_route_recovers_baseline_after_ambiguous_execution_failure(monkeypatch):
    profile = configure_office_control(monkeypatch)
    device = office_device()
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)

    async def list_devices():
        return [device]

    async def fresh_state(target, provider_id):
        live = await live_snapshot(target.id, True)
        return SimpleNamespace(normalized_values={"power.on": True}), live

    calls = []

    async def execute(target, adapter_id, operation, parameters, **kwargs):
        calls.append(dict(parameters))
        if len(calls) == 1:
            raise RuntimeError("ambiguous provider acknowledgement")
        return FakeExecutionResult()

    audits = []
    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "_fresh_safe_control_state", fresh_state)
    monkeypatch.setattr(app_module, "execute_control_command", execute)
    monkeypatch.setattr(app_module.STORE, "save_control_audit", lambda **row: audits.append(row) or 1)
    app_module.control_grants.clear()

    with TestClient(app, base_url="https://iot.test") as client:
        response = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/execute",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
    assert response.status_code == 502
    assert "baseline was restored" in response.text
    assert calls == [{"on": False}, {"on": True}]
    assert app_module.control_grants.active_count() == 0
    assert audits[-1]["outcome"] == "operator_error_recovered"


def test_security_policy_advertises_operator_broker_closed_by_default(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", raising=False)
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES", raising=False)
    with TestClient(app) as client:
        policy = client.get("/security-policy").json()
    assert policy["operator_control_broker_present"] is True
    assert policy["operator_control_broker_enabled"] is False
    assert policy["operator_control_requires_session_csrf"] is True
    assert policy["operator_control_requires_explicit_profile_scope"] is True
    assert policy["operator_control_grants_exposed_to_browser"] is False


def test_operator_broker_openapi_never_accepts_control_grant_or_bearer():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
    path = "/operator/control-session-profiles/{profile_id}/execute"
    assert path in schema["paths"]
    text = json.dumps(schema["paths"][path])
    assert "X-IOT-Operator-CSRF" in text
    assert "X-Control-Grant" not in text
    assert "Authorization" not in text
    assert "control_token" not in text


def test_dashboard_does_not_call_operator_control_broker_yet():
    with TestClient(app) as client:
        script = client.get("/static/operator.js").text
    assert "/operator/control-session-profiles/" not in script
    assert "/control-grant" not in script
    assert "X-Control-Grant" not in script
