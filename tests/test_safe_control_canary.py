import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import safe_control_canary as canary


def laundry_session():
    return {
        "device_id": "2c568630-b1a6-4efb-9b57-15aa91ee4065",
        "device_name": "Laundry Room Dimmer",
        "adapter_id": "kasa-local",
        "operation": "light.set_brightness",
        "state_provider_id": "kasa-local",
        "target_parameters": {"brightness": 50},
        "baseline_parameters": {"brightness": 72},
        "state_key": "light.brightness",
        "baseline_value": 72,
        "target_value": 50,
        "baseline_state": {"power.on": False},
        "recovery_commands": [
            {"operation": "light.set_brightness", "parameters": {"brightness": 72}},
            {"operation": "power.set", "parameters": {"on": False}},
        ],
        "allowed_operations": ["light.set_brightness", "power.set"],
    }


def test_dropin_scopes_exact_laundry_brightness_profile():
    text = canary._dropin_text(
        laundry_session(),
        {"adapter_id": "kasa-local", "implemented": True,
         "enabled": False, "enable_env": "IOT_DISCOVERY_KASA_WRITE_ENABLED"},
    )
    assert "IOT_DISCOVERY_CONTROL_ENABLED=1" in text
    assert "IOT_DISCOVERY_KASA_WRITE_ENABLED=1" in text
    assert "IOT_DISCOVERY_CONTROL_ADAPTERS=kasa-local" in text
    assert "IOT_DISCOVERY_CONTROL_OPERATIONS=light.set_brightness,power.set" in text
    assert "IOT_DISCOVERY_CONTROL_DEVICES=2c568630-b1a6-4efb-9b57-15aa91ee4065" in text
    assert f"IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS={canary.DEFAULT_LEASE_SECONDS}" in text
    assert "IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT=" in text
    assert "power.set" in text
    assert "IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED" not in text
    assert "IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES" not in text


def test_activation_helper_contains_no_grant_or_execution_path():
    source = (SCRIPTS / "safe_control_canary.py").read_text(encoding="utf-8")
    assert "/control-grant" not in source
    assert "/execute" not in source
    assert "X-Control-Grant" not in source


def test_pre_activation_requires_closed_control_chain():
    plan = {"session_plannable": True, "session": laundry_session(), "readiness": {
        "identity_ready": True, "expected_ip_matches": True,
        "expected_mac_matches": True, "state_fresh": True,
        "change_needed": True, "executor_implemented": True,
        "global_control_enabled": False, "control_token_configured": False,
    }}
    assert canary._validate_pre_activation(plan) == plan["session"]


def test_profile_plan_refreshes_bound_provider_before_planning(monkeypatch):
    calls = []
    profile = {
        "profile_id": "laundry-brightness-roundtrip",
        "device_id": laundry_session()["device_id"], "adapter_id": "kasa-local",
        "operation": "light.set_brightness", "state_provider_id": "kasa-local",
        "target_parameters": {"brightness": 50}, "expected_ip": "192.168.99.6",
        "expected_mac": "9c:a2:f4:b7:30:be", "expected_model": "KS230",
        "required_capabilities": ["kasa.local", "kasa.dimmer"],
        "required_state": {"power.on": False},
    }
    def fake_api(path, **kwargs):
        calls.append((path, kwargs.get("method", "GET")))
        if path == "/control-session-profiles":
            return [profile]
        if path.endswith("/providers/kasa-local/state"):
            return {"normalized_values": {"light.brightness": 72, "power.on": False}}
        if path.endswith("/plan"):
            return {"session_plannable": True, "profile": dict(profile)}
        raise AssertionError(path)
    monkeypatch.setattr(canary, "_api", fake_api)
    assert canary._profile_plan("laundry-brightness-roundtrip")["session_plannable"] is True
    assert calls[1][0].endswith("/providers/kasa-local/state")
    assert calls[2] == ("/control-session-profiles/laundry-brightness-roundtrip/plan", "POST")


def test_enable_rolls_back_created_artifacts_on_validation_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(canary, "CRED_DIR", tmp_path / "creds")
    monkeypatch.setattr(canary, "TOKEN_FILE", tmp_path / "creds" / "token")
    monkeypatch.setattr(canary, "MANIFEST_FILE", tmp_path / "creds" / "manifest.json")
    monkeypatch.setattr(canary, "DROPIN_DIR", tmp_path / "dropins")
    monkeypatch.setattr(canary, "DROPIN_FILE", tmp_path / "dropins" / "canary.conf")
    monkeypatch.setattr(canary, "LEGACY_DROPIN_FILE", tmp_path / "dropins" / "office-canary.conf")
    monkeypatch.setattr(canary, "LEGACY_TOKEN_FILE", tmp_path / "creds" / "office-token")
    monkeypatch.setattr(canary, "LEGACY_SAFE_DROPIN_FILE", tmp_path / "dropins" / "legacy-safe.conf")
    monkeypatch.setattr(canary, "LEGACY_SAFE_TOKEN_FILE", tmp_path / "creds" / "legacy-safe.token")
    monkeypatch.setattr(canary, "LEGACY_SAFE_MANIFEST_FILE", tmp_path / "creds" / "legacy-safe.json")
    monkeypatch.setattr(canary, "_require_root", lambda: None)
    monkeypatch.setattr(canary, "_run", lambda *args: None)
    monkeypatch.setattr(canary, "_validate_closed_policy", lambda: None)
    session = laundry_session()
    plan = {"profile": {"profile_id": "laundry-brightness-roundtrip"}, "session": session}
    monkeypatch.setattr(canary, "_profile_plan", lambda profile_id: plan)
    monkeypatch.setattr(canary, "_validate_pre_activation", lambda payload: session)
    monkeypatch.setattr(canary, "_executor", lambda adapter: {
        "adapter_id": adapter, "implemented": True, "enabled": False,
        "enable_env": "IOT_DISCOVERY_KASA_WRITE_ENABLED",
    })
    calls = {"restart": 0}
    monkeypatch.setattr(canary, "_restart", lambda: calls.__setitem__("restart", calls["restart"] + 1))
    monkeypatch.setattr(canary, "_cancel_expiry_timer", lambda: None)
    monkeypatch.setattr(
        canary, "_validate_post_activation",
        lambda profile_id, expected, operator_control=False: (_ for _ in ()).throw(RuntimeError("post failed")),
    )
    monkeypatch.setattr(canary, "_api", lambda path, **kwargs: {
        "enabled": False, "allowed_devices": [], "allowed_adapters": [], "allowed_operations": []
    })
    with pytest.raises(RuntimeError, match="post failed"):
        canary.enable("laundry-brightness-roundtrip")
    assert calls["restart"] == 2
    assert not canary.TOKEN_FILE.exists()
    assert not canary.MANIFEST_FILE.exists()
    assert not canary.DROPIN_FILE.exists()


def test_legacy_office_artifacts_block_generic_arming(monkeypatch, tmp_path):
    monkeypatch.setattr(canary, "DROPIN_FILE", tmp_path / "safe.conf")
    monkeypatch.setattr(canary, "TOKEN_FILE", tmp_path / "safe.token")
    monkeypatch.setattr(canary, "MANIFEST_FILE", tmp_path / "safe.json")
    legacy = tmp_path / "office-canary.conf"
    legacy.write_text("legacy")
    monkeypatch.setattr(canary, "LEGACY_DROPIN_FILE", legacy)
    monkeypatch.setattr(canary, "LEGACY_TOKEN_FILE", tmp_path / "office.token")
    monkeypatch.setattr(canary, "LEGACY_SAFE_DROPIN_FILE", tmp_path / "legacy-safe.conf")
    monkeypatch.setattr(canary, "LEGACY_SAFE_TOKEN_FILE", tmp_path / "legacy-safe.token")
    monkeypatch.setattr(canary, "LEGACY_SAFE_MANIFEST_FILE", tmp_path / "legacy-safe.json")
    with pytest.raises(RuntimeError, match="Legacy Office canary artifacts"):
        canary._validate_no_conflicting_artifacts()


def test_post_activation_treats_allowed_operation_order_as_irrelevant(monkeypatch):
    expected = laundry_session()
    actual = dict(expected)
    actual["allowed_operations"] = list(reversed(expected["allowed_operations"]))
    monkeypatch.setattr(canary, "_profile_plan", lambda profile_id: {
        "session_plannable": True,
        "readiness": {"activation_ready": True, "blockers": []},
        "session": actual,
    })
    monkeypatch.setattr(canary, "_api", lambda path, **kwargs: {
        "enabled": True,
        "allowed_devices": [expected["device_id"]],
        "allowed_adapters": [expected["adapter_id"]],
        "allowed_operations": list(reversed(expected["allowed_operations"])),
        "operator_control_broker_enabled": False,
        "operator_control_lease_configured": True,
        "operator_control_lease_active": True,
    })
    monkeypatch.setattr(canary, "_executor", lambda adapter: {
        "adapter_id": adapter, "implemented": True, "enabled": True,
    })
    canary._validate_post_activation("laundry-brightness-roundtrip", expected)


def test_operator_dropin_scopes_exact_registered_profile():
    profile_id = "laundry-brightness-roundtrip"
    text = canary._dropin_text(
        laundry_session(),
        {"adapter_id": "kasa-local", "implemented": True,
         "enabled": False, "enable_env": "IOT_DISCOVERY_KASA_WRITE_ENABLED"},
        operator_profile=profile_id,
    )
    assert "IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED=1" in text
    assert f"IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES={profile_id}" in text
    assert text.count("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES=") == 1


def test_closed_policy_rejects_preexisting_operator_broker(monkeypatch):
    def fake_api(path, **kwargs):
        if path == "/control-policy":
            return {"enabled": False, "allowed_devices": [], "allowed_adapters": [], "allowed_operations": []}
        if path == "/security-policy":
            return {"operator_control_broker_enabled": True}
        raise AssertionError(path)
    monkeypatch.setattr(canary, "_api", fake_api)
    with pytest.raises(RuntimeError, match="operator control broker is already enabled"):
        canary._validate_closed_policy()


def test_api_transport_uses_local_ca_when_managed_tls_is_active(monkeypatch, tmp_path):
    dropin = tmp_path / "tls.conf"
    dropin.write_text("[Service]\n")
    ca = tmp_path / "local-ca.crt"
    ca.write_text("test-ca")
    fake_context = type("Context", (), {"check_hostname": True})()
    calls = []
    monkeypatch.setattr(canary, "TLS_DROPIN_FILE", dropin)
    monkeypatch.setattr(canary, "TLS_CA_CERT", ca)
    monkeypatch.setattr(
        canary.ssl, "create_default_context",
        lambda *, cafile: calls.append(cafile) or fake_context,
    )
    base_url, context = canary._api_transport()
    assert base_url == canary.HTTPS_BASE_URL
    assert context is fake_context
    assert context.check_hostname is False
    assert calls == [str(ca)]


def test_enable_operator_mode_writes_exact_profile_scope(monkeypatch, tmp_path):
    profile_id = "laundry-brightness-roundtrip"
    monkeypatch.setattr(canary, "CRED_DIR", tmp_path / "creds")
    monkeypatch.setattr(canary, "TOKEN_FILE", tmp_path / "creds" / "token")
    monkeypatch.setattr(canary, "MANIFEST_FILE", tmp_path / "creds" / "manifest.json")
    monkeypatch.setattr(canary, "DROPIN_DIR", tmp_path / "dropins")
    monkeypatch.setattr(canary, "DROPIN_FILE", tmp_path / "dropins" / "canary.conf")
    monkeypatch.setattr(canary, "LEGACY_DROPIN_FILE", tmp_path / "dropins" / "office.conf")
    monkeypatch.setattr(canary, "LEGACY_TOKEN_FILE", tmp_path / "creds" / "office.token")
    monkeypatch.setattr(canary, "LEGACY_SAFE_DROPIN_FILE", tmp_path / "dropins" / "legacy-safe.conf")
    monkeypatch.setattr(canary, "LEGACY_SAFE_TOKEN_FILE", tmp_path / "creds" / "legacy-safe.token")
    monkeypatch.setattr(canary, "LEGACY_SAFE_MANIFEST_FILE", tmp_path / "creds" / "legacy-safe.json")
    monkeypatch.setattr(canary, "_require_root", lambda: None)
    monkeypatch.setattr(canary, "_run", lambda *args: None)
    monkeypatch.setattr(canary, "_validate_closed_policy", lambda: None)
    session = laundry_session()
    plan = {"profile": {"profile_id": profile_id}, "session": session}
    monkeypatch.setattr(canary, "_profile_plan", lambda value: plan)
    monkeypatch.setattr(canary, "_validate_pre_activation", lambda payload: session)
    monkeypatch.setattr(canary, "_executor", lambda adapter: {
        "adapter_id": adapter, "implemented": True, "enabled": False,
        "enable_env": "IOT_DISCOVERY_KASA_WRITE_ENABLED",
    })
    monkeypatch.setattr(canary, "_restart", lambda: None)
    lease_seen = []
    monkeypatch.setattr(canary, "_schedule_expiry", lambda value: lease_seen.append(value))
    seen = {}
    monkeypatch.setattr(
        canary, "_validate_post_activation",
        lambda value, expected, operator_control=False: seen.update(
            profile_id=value, operator_control=operator_control
        ),
    )
    canary.enable(profile_id, operator_control=True)
    text = canary.DROPIN_FILE.read_text(encoding="utf-8")
    manifest = __import__("json").loads(canary.MANIFEST_FILE.read_text(encoding="utf-8"))
    assert f"IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES={profile_id}" in text
    assert "IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED=1" in text
    assert manifest["operator_control"] == {"enabled": True, "profile_id": profile_id}
    assert seen == {"profile_id": profile_id, "operator_control": True}
    assert lease_seen == [canary.DEFAULT_LEASE_SECONDS]
    assert manifest["lease"]["ttl_seconds"] == canary.DEFAULT_LEASE_SECONDS
    assert manifest["lease"]["expires_at"] > manifest["lease"]["armed_at"]
    expiry_line = next(
        line for line in text.splitlines()
        if line.startswith("Environment=IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT=")
    )
    dropin_expiry = float(expiry_line.rsplit("=", 1)[1])
    assert abs(dropin_expiry - manifest["lease"]["expires_at"]) < 0.001


def test_external_operator_control_dropin_blocks_operator_arming(monkeypatch, tmp_path):
    unit = tmp_path / "iot-discovery.service"
    unit.write_text("[Service]\n")
    dropins = tmp_path / "dropins"
    dropins.mkdir()
    other = dropins / "external-control.conf"
    other.write_text(
        "[Service]\nEnvironment=IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES=office-power-roundtrip\n"
    )
    monkeypatch.setattr(canary, "UNIT_FILE", unit)
    monkeypatch.setattr(canary, "DROPIN_DIR", dropins)
    monkeypatch.setattr(canary, "DROPIN_FILE", dropins / "safe-control-canary.conf")
    with pytest.raises(RuntimeError, match="External operator-control configuration"):
        canary._validate_no_external_operator_control_config()


def test_safe_control_artifacts_use_runtime_paths():
    assert canary.DROPIN_FILE.as_posix().startswith("/run/systemd/system/")
    assert canary.TOKEN_FILE.as_posix().startswith("/run/iot-discovery-safe-control/")
    assert canary.MANIFEST_FILE.as_posix().startswith("/run/iot-discovery-safe-control/")
    assert canary.TLS_DROPIN_FILE.as_posix().startswith("/etc/systemd/system/")


def test_safe_control_lease_bounds():
    assert canary._bounded_lease_seconds(60) == 60
    assert canary._bounded_lease_seconds("900") == 900
    assert canary._bounded_lease_seconds(3600) == 3600
    with pytest.raises(RuntimeError, match="between"):
        canary._bounded_lease_seconds(59)
    with pytest.raises(RuntimeError, match="between"):
        canary._bounded_lease_seconds(3601)


def test_schedule_expiry_uses_transient_systemd_timer(monkeypatch):
    calls = []
    monkeypatch.setattr(canary, "_cancel_expiry_timer", lambda: calls.append(("cancel",)))
    monkeypatch.setattr(canary, "_run", lambda *args: calls.append(args))
    canary._schedule_expiry(120)
    assert calls[0] == ("cancel",)
    command = calls[1]
    assert command[0] == "systemd-run"
    assert "--collect" in command
    assert f"--unit={canary.EXPIRY_UNIT}" in command
    assert "--on-active=120s" in command
    assert command[-2:] == ("disable", "--expired")


def test_parse_enable_args_supports_operator_and_custom_ttl():
    profile, operator_control, lease = canary._parse_enable_args(
        ["laundry-brightness-roundtrip", "--operator", "--ttl", "300"]
    )
    assert profile == "laundry-brightness-roundtrip"
    assert operator_control is True
    assert lease == 300
