import asyncio
import json
import time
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
    current_operator_control_lease,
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
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS", "900")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", "4102444800")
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


def test_operator_control_lease_defaults_closed_and_expires(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", raising=False)
    monkeypatch.delenv("IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS", raising=False)
    lease = current_operator_control_lease(clock=lambda: 100.0)
    assert lease.configured is False
    assert lease.active is False
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", "110")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS", "60")
    active = current_operator_control_lease(clock=lambda: 100.0)
    assert active.active is True
    assert active.remaining_seconds == 10
    expired = current_operator_control_lease(clock=lambda: 111.0)
    assert expired.active is False
    assert expired.remaining_seconds == 0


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


def test_expired_lease_blocks_new_operator_action_but_not_recovery_authorization(monkeypatch):
    profile = configure_office_control(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", "1")
    decision = evaluate_operator_control_authorization(profile.profile_id)
    assert decision.allowed is False
    assert decision.lease_active is False
    assert any("expired" in reason.lower() for reason in decision.reasons)
    with pytest.raises(PermissionError, match="expired"):
        broker_control_authorization(profile, profile.operation)
    recovery = broker_control_authorization(
        profile, profile.operation, require_active_lease=False
    )
    assert recovery.allowed is True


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
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS", "900")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", "4102444800")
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


def test_operator_prepare_defaults_denied_before_device_io(monkeypatch):
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    monkeypatch.setattr(
        app_module.registry, "list_devices",
        lambda: (_ for _ in ()).throw(AssertionError("device I/O must not start")),
    )
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", raising=False)
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.post(
            "/operator/control-session-profiles/office-power-roundtrip/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
    assert response.status_code == 403
    assert "disabled by default" in response.text


def test_expired_lease_blocks_prepare_before_device_io(monkeypatch):
    profile = configure_office_control(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", "1")
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    monkeypatch.setattr(
        app_module.registry, "list_devices",
        lambda: (_ for _ in ()).throw(AssertionError("device I/O must not start after lease expiry")),
    )
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
    assert response.status_code == 403
    assert "expired" in response.text.lower()


def test_short_active_lease_blocks_prepare_before_device_io(monkeypatch):
    profile = configure_office_control(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", str(time.time() + 10))
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    monkeypatch.setattr(
        app_module.registry, "list_devices",
        lambda: (_ for _ in ()).throw(AssertionError("device I/O must not start with a short lease")),
    )
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
    assert response.status_code == 403
    assert "at least" in response.text.lower()
    assert "remaining" in response.text.lower()


def test_operator_execute_requires_prepared_confirmation_before_device_io(monkeypatch):
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)
    monkeypatch.setattr(
        app_module.registry, "list_devices",
        lambda: (_ for _ in ()).throw(AssertionError("device I/O must not start")),
    )
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.post(
            "/operator/control-session-profiles/office-power-roundtrip/execute",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
    assert response.status_code == 403
    assert "prepared operator confirmation" in response.text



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

    values = [True, True, False]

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

    app_module.operator_confirmations.clear()
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        prepared = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
        assert prepared.status_code == 200
        prepared_payload = prepared.json()
        confirmation = prepared_payload["confirmation"]
        assert "grant" not in json.dumps(prepared_payload).lower()
        assert "control_token" not in json.dumps(prepared_payload).lower()
        assert app_module.operator_confirmations.active_count() == 1
        response = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Operator-Confirmation": confirmation,
            },
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["executed"] is True
    assert payload["verified"] is True
    assert payload["value"] is False
    assert "grant" not in json.dumps(payload).lower()
    assert app_module.control_grants.active_count() == 0
    assert app_module.operator_confirmations.active_count() == 0
    assert [row["outcome"] for row in audits] == ["operator_grant_issued", "operator_success"]
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        replay = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Operator-Confirmation": confirmation,
            },
        )
    assert replay.status_code == 403
    assert "already used" in replay.text


def test_operator_confirmation_is_bound_to_operator_session(monkeypatch):
    profile = configure_office_control(monkeypatch)
    device = office_device()
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)

    async def list_devices():
        return [device]

    async def fresh_state(target, provider_id):
        live = await live_snapshot(target.id, True)
        return SimpleNamespace(normalized_values={"power.on": True}), live

    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "_fresh_safe_control_state", fresh_state)
    app_module.operator_confirmations.clear()
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "first-cookie")
        prepared = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
        assert prepared.status_code == 200
        client.cookies.set("iot_operator_session", "different-cookie")
        response = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Operator-Confirmation": prepared.json()["confirmation"],
            },
        )
    assert response.status_code == 403
    assert "session binding" in response.text
    assert app_module.operator_confirmations.active_count() == 0


def test_operator_confirmation_is_consumed_if_fresh_state_changes_before_execution(monkeypatch):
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

    async def must_not_execute(*args, **kwargs):
        raise AssertionError("provider write must not run after prepared state changes")

    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "_fresh_safe_control_state", fresh_state)
    monkeypatch.setattr(app_module, "execute_control_command", must_not_execute)
    app_module.operator_confirmations.clear()
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        prepared = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
        assert prepared.status_code == 200
        response = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Operator-Confirmation": prepared.json()["confirmation"],
            },
        )
    assert response.status_code == 409
    assert app_module.operator_confirmations.active_count() == 0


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
            monkeypatch.setenv("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", "1")
            raise RuntimeError("ambiguous provider acknowledgement")
        return FakeExecutionResult()

    audits = []
    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "_fresh_safe_control_state", fresh_state)
    monkeypatch.setattr(app_module, "execute_control_command", execute)
    monkeypatch.setattr(app_module.STORE, "save_control_audit", lambda **row: audits.append(row) or 1)
    app_module.control_grants.clear()

    app_module.operator_confirmations.clear()
    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        prepared = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/prepare",
            headers={"X-IOT-Operator-CSRF": "csrf"},
        )
        assert prepared.status_code == 200
        response = client.post(
            f"/operator/control-session-profiles/{profile.profile_id}/execute",
            headers={
                "X-IOT-Operator-CSRF": "csrf",
                "X-IOT-Operator-Confirmation": prepared.json()["confirmation"],
            },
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
    assert policy["operator_control_confirmation_required"] is True
    assert 10 <= policy["operator_control_confirmation_ttl_seconds"] <= 120
    assert policy["operator_control_lease_configured"] is False
    assert policy["operator_control_lease_active"] is False
    assert policy["operator_control_lease_remaining_seconds"] == 0
    assert policy["dashboard_operator_control_ui_present"] is True
    assert policy["dashboard_mutating_control_exposed"] is False


def test_operator_broker_openapi_requires_confirmation_but_never_control_grant_or_bearer():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
    prepare_path = "/operator/control-session-profiles/{profile_id}/prepare"
    execute_path = "/operator/control-session-profiles/{profile_id}/execute"
    assert prepare_path in schema["paths"]
    assert execute_path in schema["paths"]
    prepare_text = json.dumps(schema["paths"][prepare_path])
    execute_text = json.dumps(schema["paths"][execute_path])
    assert "X-IOT-Operator-CSRF" in prepare_text
    assert "X-IOT-Operator-CSRF" in execute_text
    assert "X-IOT-Operator-Confirmation" in execute_text
    for text in (prepare_text, execute_text):
        assert "X-Control-Grant" not in text
        assert "Authorization" not in text
        assert "control_token" not in text


def test_dashboard_calls_only_confirmed_operator_broker_not_raw_control_routes():
    with TestClient(app) as client:
        operator_script = client.get("/static/operator.js").text
        dashboard_script = client.get("/static/app.js").text
    assert "/operator/control-session-profiles/" in operator_script
    assert 'X-IOT-Operator-Confirmation' in operator_script
    assert 'window.confirm(operatorConfirmationMessage(prepared))' in dashboard_script
    assert "/control-grant" not in operator_script
    assert "X-Control-Grant" not in operator_script
    assert "/devices/${encodeURIComponent(deviceId)}/execute" not in operator_script
