from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.live_state import LiveStateStore
from iot_discovery.models import DeviceRecord
from iot_discovery.operator_sessions import OperatorSessionStatus
from iot_discovery.quick_control import describe_quick_controls

DIMMER_ID = "dimmer-1"
TV_ID = "tv-1"
HEADERS = {"X-IOT-Operator-CSRF": "csrf"}


def dimmer() -> DeviceRecord:
    return DeviceRecord(
        id=DIMMER_ID, names={"Laundry"}, ip_addresses={"192.0.2.6"},
        capabilities={"kasa.local", "power.switch", "kasa.dimmer"},
        device_type="smart_dimmer", category="smart_home", area="Laundry",
    )


def tv() -> DeviceRecord:
    return DeviceRecord(
        id=TV_ID, names={"Living Room TV"}, ip_addresses={"192.0.2.9"},
        capabilities={"media.upnp_renderer"}, device_type="tv", category="media",
    )


def authenticated(*args, **kwargs):
    return OperatorSessionStatus(
        authenticated=True, expires_at="2099-01-01T00:00:00Z",
        csrf_required=True, reason="Operator session accepted.",
    )


def enable(monkeypatch, *, devices=(DIMMER_ID, TV_ID), operations=None):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_QUICK_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "server-side-secret")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "kasa-local,upnp-av")
    monkeypatch.setenv(
        "IOT_DISCOVERY_CONTROL_OPERATIONS",
        operations or "power.set,light.set_brightness,media.set_volume,media.play,media.pause",
    )
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", ",".join(devices))
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")


def wire(monkeypatch, *, read_value=None, execute=None):
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated)
    audits = []

    async def list_devices():
        return [dimmer(), tv()]

    async def default_execute(*args, **kwargs):
        return SimpleNamespace(executed=True)

    async def fresh_state(target, provider_id):
        return SimpleNamespace(normalized_values=read_value or {}), None

    monkeypatch.setattr(app_module.registry, "list_devices", list_devices)
    monkeypatch.setattr(app_module, "execute_control_command", execute or default_execute)
    monkeypatch.setattr(app_module, "_fresh_safe_control_state", fresh_state)
    monkeypatch.setattr(app_module.STORE, "save_control_audit", lambda **row: audits.append(row) or 1)
    app_module.control_grants.clear()
    return audits


def client():
    c = TestClient(app, base_url="https://iot.test")
    c.cookies.set("iot_operator_session", "operator-cookie")
    return c


def test_quick_control_is_closed_by_default(monkeypatch):
    for name in (
        "IOT_DISCOVERY_OPERATOR_QUICK_CONTROL_ENABLED", "IOT_DISCOVERY_CONTROL_ENABLED",
        "IOT_DISCOVERY_CONTROL_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    wire(monkeypatch)
    with client() as c:
        inventory = c.get("/operator/quick-control").json()
        assert inventory["enabled"] is False
        assert inventory["devices"] == []
        blocked = c.post(f"/operator/quick-control/{DIMMER_ID}", headers=HEADERS,
                         json={"operation": "power.set", "parameters": {"on": True}})
    assert blocked.status_code == 403


def test_inventory_only_lists_allowlisted_devices_with_kind(monkeypatch):
    enable(monkeypatch, devices=(DIMMER_ID,))
    wire(monkeypatch)
    assert describe_quick_controls(tv()) is None
    with client() as c:
        inventory = c.get("/operator/quick-control").json()
    assert inventory["enabled"] is True
    assert [d["device_id"] for d in inventory["devices"]] == [DIMMER_ID]
    entry = inventory["devices"][0]
    assert entry["kind"] == "dimmer"
    assert {c["operation"] for c in entry["controls"]} == {"power.set", "light.set_brightness"}


def test_tv_controls_exclude_operations_not_in_allowlist(monkeypatch):
    enable(monkeypatch)
    controls = describe_quick_controls(tv())
    assert controls["kind"] == "tv"
    assert {c["operation"] for c in controls["controls"]} == {"media.set_volume", "media.play", "media.pause"}


def test_inventory_requires_operator_session(monkeypatch):
    enable(monkeypatch)
    wire(monkeypatch)
    monkeypatch.setattr(
        app_module.operator_sessions, "verify",
        lambda *a, **k: OperatorSessionStatus(authenticated=False, reason="Operator session required."),
    )
    with TestClient(app, base_url="https://iot.test") as c:
        assert c.get("/operator/quick-control").status_code == 403


def test_dimmer_brightness_executes_verifies_and_audits(monkeypatch):
    enable(monkeypatch)
    calls = []

    async def execute(device, adapter_id, operation, parameters, **kwargs):
        calls.append((device.id, adapter_id, operation, parameters))
        return SimpleNamespace(executed=True)

    audits = wire(monkeypatch, read_value={"light.brightness": 40}, execute=execute)
    with client() as c:
        response = c.post(f"/operator/quick-control/{DIMMER_ID}", headers=HEADERS,
                          json={"operation": "light.set_brightness", "parameters": {"brightness": 40}})
    assert response.status_code == 200
    assert response.json()["verified"] is True
    assert calls == [(DIMMER_ID, "kasa-local", "light.set_brightness", {"brightness": 40})]
    assert audits[-1]["outcome"] == "operator_quick_success"
    assert "grant" not in response.text.lower()


def test_verification_mismatch_reports_failure(monkeypatch):
    enable(monkeypatch)
    audits = wire(monkeypatch, read_value={"power.on": False})
    with client() as c:
        response = c.post(f"/operator/quick-control/{DIMMER_ID}", headers=HEADERS,
                          json={"operation": "power.set", "parameters": {"on": True}})
    assert response.status_code == 502
    assert audits[-1]["outcome"] == "operator_quick_error"


def test_tv_volume_executes_through_upnp(monkeypatch):
    enable(monkeypatch)
    calls = []

    async def execute(device, adapter_id, operation, parameters, **kwargs):
        calls.append((adapter_id, operation, parameters))
        return SimpleNamespace(executed=True)

    wire(monkeypatch, execute=execute)
    with client() as c:
        response = c.post(f"/operator/quick-control/{TV_ID}", headers=HEADERS,
                          json={"operation": "media.set_volume", "parameters": {"volume": 20}})
    assert response.status_code == 200
    assert calls == [("upnp-av", "media.set_volume", {"volume": 20})]


def test_unlisted_device_operation_and_bad_values_are_rejected(monkeypatch):
    enable(monkeypatch, devices=(DIMMER_ID,))

    async def must_not_execute(*args, **kwargs):
        raise AssertionError("executor must not run")

    wire(monkeypatch, execute=must_not_execute)
    with client() as c:
        unlisted = c.post(f"/operator/quick-control/{TV_ID}", headers=HEADERS,
                          json={"operation": "media.play", "parameters": {}})
        bad_value = c.post(f"/operator/quick-control/{DIMMER_ID}", headers=HEADERS,
                           json={"operation": "light.set_brightness", "parameters": {"brightness": 500}})
        unknown_op = c.post(f"/operator/quick-control/{DIMMER_ID}", headers=HEADERS,
                            json={"operation": "firmware.update", "parameters": {}})
        missing = c.post("/operator/quick-control/nope", headers=HEADERS,
                         json={"operation": "power.set", "parameters": {"on": True}})
    assert unlisted.status_code == 403
    assert bad_value.status_code == 400
    assert unknown_op.status_code == 400
    assert missing.status_code == 404


def test_missing_csrf_is_rejected(monkeypatch):
    enable(monkeypatch)
    wire(monkeypatch)

    def csrf_required(*args, require_csrf=False, csrf_token=None, **kwargs):
        if require_csrf and not csrf_token:
            return OperatorSessionStatus(authenticated=False, reason="CSRF token required.")
        return authenticated()

    monkeypatch.setattr(app_module.operator_sessions, "verify", csrf_required)
    with client() as c:
        response = c.post(f"/operator/quick-control/{DIMMER_ID}",
                          json={"operation": "power.set", "parameters": {"on": True}})
    assert response.status_code == 403


def test_dashboard_serves_mobile_quick_control_view():
    with TestClient(app) as c:
        page = c.get("/").text
        script = c.get("/static/quick.js").text
        operator_js = c.get("/static/operator.js").text
    assert 'id="controlsView"' in page and 'id="tabControls"' in page
    assert "/static/quick.js" in page and "viewport-fit=cover" in page
    assert "/operator/quick-control" in operator_js
    assert "X-Control-Grant" not in script and "Authorization" not in script


# ---- authorization-source regression tests ---------------------------------

import pytest
from pydantic import ValidationError

from iot_discovery.control_authorization import ControlAuthorization, require_control_authorization
from iot_discovery.control_grants import ControlGrantStore
from iot_discovery.executor_authorization import require_executor_authorization
from iot_discovery.quick_control import quick_control_authorization


def session(authenticated=True):
    return OperatorSessionStatus(
        authenticated=authenticated, expires_at="2099-01-01T00:00:00Z",
        csrf_required=True, reason="ok" if authenticated else "Operator session required.",
    )


def test_quick_authorization_records_operator_session_not_a_control_token(monkeypatch):
    enable(monkeypatch)
    auth = quick_control_authorization(dimmer(), "kasa-local", "power.set", session())
    assert auth.allowed is True
    assert auth.authority_source == "operator_session"
    assert auth.operator_session_verified is True
    assert auth.token_valid is False


def test_quick_authorization_requires_authenticated_operator_session(monkeypatch):
    enable(monkeypatch)
    with pytest.raises(PermissionError, match="Operator session required"):
        quick_control_authorization(dimmer(), "kasa-local", "power.set", session(authenticated=False))


def test_quick_authorization_keeps_every_existing_gate(monkeypatch):
    enable(monkeypatch, devices=(TV_ID,))
    with pytest.raises(PermissionError, match="Device is not explicitly enabled"):
        quick_control_authorization(dimmer(), "kasa-local", "power.set", session())
    enable(monkeypatch)
    with pytest.raises(PermissionError, match="not available for quick control"):
        quick_control_authorization(dimmer(), "kasa-local", "firmware.update", session())
    monkeypatch.delenv("IOT_DISCOVERY_CONTROL_TOKEN")
    with pytest.raises(PermissionError, match="token"):
        quick_control_authorization(dimmer(), "kasa-local", "power.set", session())
    enable(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_QUICK_CONTROL_ENABLED", "0")
    with pytest.raises(PermissionError, match="disabled by default"):
        quick_control_authorization(dimmer(), "kasa-local", "power.set", session())


def test_operator_session_authority_cannot_claim_a_valid_control_token():
    common = dict(device_id="d", adapter_id="a", operation="power.set", allowed=True)
    with pytest.raises(ValidationError, match="cannot claim a valid control token"):
        ControlAuthorization(
            **common, token_configured=True, token_valid=True,
            authority_source="operator_session", operator_session_verified=True,
        )
    with pytest.raises(ValidationError, match="requires a verified operator session"):
        ControlAuthorization(**common, authority_source="operator_session", operator_session_verified=False)
    with pytest.raises(ValidationError, match="cannot claim an operator-session"):
        ControlAuthorization(**common, token_valid=True, operator_session_verified=True)


def test_mutating_a_quick_authorization_into_a_token_one_is_refused_at_use(monkeypatch):
    enable(monkeypatch)
    auth = quick_control_authorization(dimmer(), "kasa-local", "power.set", session())
    forged = auth.model_copy(update={"token_valid": True})  # validators do not run here
    with pytest.raises(PermissionError, match="cannot claim a valid control token"):
        require_control_authorization(forged)
    with pytest.raises(PermissionError, match="cannot claim a valid control token"):
        ControlGrantStore().issue(DIMMER_ID, "kasa-local", "power.set", {"on": True}, authorization=forged)
    stripped = auth.model_copy(update={"operator_session_verified": False})
    with pytest.raises(PermissionError, match="requires a verified operator session"):
        require_control_authorization(stripped)


def test_grant_round_trip_preserves_operator_session_authority(monkeypatch):
    enable(monkeypatch)
    store = ControlGrantStore()
    params = {"on": True}
    quick = quick_control_authorization(dimmer(), "kasa-local", "power.set", session())
    grant = store.issue(DIMMER_ID, "kasa-local", "power.set", params, authorization=quick)
    consumed = store.consume(grant["grant"], DIMMER_ID, "kasa-local", "power.set", params)
    assert consumed.authority_source == "operator_session"
    assert consumed.operator_session_verified is True
    assert consumed.token_valid is False
    # The executor admission guard still accepts it (allowed + allowlists), without a token.
    assert require_executor_authorization(consumed, dimmer(), "kasa-local", "power.set", params) == "legacy"


def test_legacy_control_token_grants_are_unchanged(monkeypatch):
    enable(monkeypatch)
    store = ControlGrantStore()
    params = {"on": True}
    legacy = ControlAuthorization(
        device_id=DIMMER_ID, adapter_id="kasa-local", operation="power.set", allowed=True,
        token_configured=True, token_valid=True, policy_enabled=True, device_allowed=True,
        adapter_allowed=True, operation_allowed=True,
    )
    grant = store.issue(DIMMER_ID, "kasa-local", "power.set", params, authorization=legacy)
    consumed = store.consume(grant["grant"], DIMMER_ID, "kasa-local", "power.set", params)
    assert consumed.authority_source == "control_token"
    assert consumed.token_valid is True
    assert consumed.operator_session_verified is False


def test_route_hands_executor_an_operator_session_authorization(monkeypatch):
    enable(monkeypatch)
    seen = []

    async def execute(device, adapter_id, operation, parameters, *, authorization, **kwargs):
        seen.append(authorization)
        return SimpleNamespace(executed=True)

    wire(monkeypatch, read_value={"power.on": True}, execute=execute)
    with client() as c:
        response = c.post(f"/operator/quick-control/{DIMMER_ID}", headers=HEADERS,
                          json={"operation": "power.set", "parameters": {"on": True}})
    assert response.status_code == 200
    assert len(seen) == 1
    assert seen[0].authority_source == "operator_session"
    assert seen[0].operator_session_verified is True
    assert seen[0].token_valid is False


def test_unauthenticated_session_status_never_reaches_executor(monkeypatch):
    enable(monkeypatch)

    async def must_not_execute(*args, **kwargs):
        raise AssertionError("executor must not run")

    wire(monkeypatch, execute=must_not_execute)
    monkeypatch.setattr(app_module.operator_sessions, "verify", lambda *a, **k: session(authenticated=False))
    with client() as c:
        response = c.post(f"/operator/quick-control/{DIMMER_ID}", headers=HEADERS,
                          json={"operation": "power.set", "parameters": {"on": True}})
    assert response.status_code == 403


def test_quick_error_audit_preserves_kasa_failure_stage(monkeypatch):
    from iot_discovery.kasa_runtime import KasaReadFailure
    enable(monkeypatch)

    async def fail(*args, **kwargs):
        error = KasaReadFailure('timeout', 'device_timeout', 'Kasa device state request timed out.')
        error.stage = 'state_confirmation'
        raise error

    audits = wire(monkeypatch, execute=fail)
    with client() as c:
        response = c.post(f'/operator/quick-control/{DIMMER_ID}', headers=HEADERS,
                          json={'operation': 'power.set', 'parameters': {'on': True}})
    assert response.status_code == 502
    assert audits[-1]['detail']['failure']['stage'] == 'state_confirmation'
    assert audits[-1]['outcome'] == 'operator_quick_error'


@pytest.mark.parametrize('result', [SimpleNamespace(executed=False), SimpleNamespace()])
def test_quick_control_never_reports_success_without_execution(monkeypatch, result):
    enable(monkeypatch)

    async def execute(*args, **kwargs):
        return result

    audits = wire(monkeypatch, read_value={'power.on': True}, execute=execute)
    with client() as c:
        response = c.post(f'/operator/quick-control/{DIMMER_ID}', headers=HEADERS,
                          json={'operation': 'power.set', 'parameters': {'on': True}})
    assert response.status_code == 502
    assert [row['outcome'] for row in audits] == ['operator_quick_error']
