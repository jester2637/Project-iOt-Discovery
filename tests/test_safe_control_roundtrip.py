import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import safe_control_roundtrip as roundtrip


def session():
    return {
        "device_id": "laundry-1", "adapter_id": "kasa-local",
        "operation": "light.set_brightness", "state_provider_id": "kasa-local",
        "target_parameters": {"brightness": 50},
        "baseline_parameters": {"brightness": 72},
        "state_key": "light.brightness", "baseline_value": 72,
        "target_value": 50, "baseline_state": {"power.on": False},
        "recovery_commands": [
            {"operation": "light.set_brightness", "parameters": {"brightness": 72}},
            {"operation": "power.set", "parameters": {"on": False}},
        ],
        "allowed_operations": ["light.set_brightness", "power.set"],
    }


def test_power_can_change_during_target_but_must_be_restored_at_baseline():
    s = session()
    assert roundtrip._baseline_matches(s, {"power.on": False, "light.brightness": 72}) is True
    assert roundtrip._baseline_matches(s, {"power.on": True, "light.brightness": 50}) is False


def test_issue_execute_uses_single_grant_without_bearer_fallback(monkeypatch):
    calls = []
    def fake_api(path, **kwargs):
        calls.append((path, kwargs))
        if path.endswith("/control-grant"):
            return {"grant": "one-time"}
        if path.endswith("/execute"):
            return {"executed": True}
        raise AssertionError(path)
    monkeypatch.setattr(roundtrip.canary, "_api", fake_api)
    roundtrip._issue_and_execute(
        session(), "light.set_brightness", {"brightness": 50}, "secret"
    )
    grant = calls[0]
    execute = calls[1]
    assert grant[1]["headers"] == {"Authorization": "Bearer secret"}
    assert execute[1]["headers"] == {"X-Control-Grant": "one-time"}
    assert "Authorization" not in execute[1]["headers"]


def test_unscoped_recovery_operation_fails_before_api_call(monkeypatch):
    monkeypatch.setattr(
        roundtrip.canary, "_api", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError()),
    )
    with pytest.raises(RuntimeError, match="does not authorize"):
        roundtrip._issue_and_execute(session(), "media.set_volume", {"volume": 10}, "secret")


def test_recovery_runs_brightness_then_power_restore(monkeypatch):
    calls = []
    monkeypatch.setattr(
        roundtrip, "_issue_and_execute",
        lambda sess, operation, params, token: calls.append((operation, params, token)),
    )
    monkeypatch.setattr(roundtrip, "_verify_baseline", lambda sess: calls.append(("verify",)))
    roundtrip._run_recovery(session(), "secret")
    assert calls == [
        ("light.set_brightness", {"brightness": 72}, "secret"),
        ("power.set", {"on": False}, "secret"),
        ("verify",),
    ]


def test_roundtrip_source_never_prints_control_token():
    source = (SCRIPTS / "safe_control_roundtrip.py").read_text(encoding="utf-8")
    assert "print(token" not in source
    assert "print(TOKEN" not in source


def test_successful_roundtrip_targets_recovers_and_disarms(monkeypatch):
    s = session()
    calls = []
    monkeypatch.setattr(roundtrip.canary, "_require_root", lambda: None)
    monkeypatch.setattr(roundtrip.canary, "load_manifest", lambda: {"profile": {}, "session": s})
    monkeypatch.setattr(roundtrip.canary, "load_token", lambda: "secret")
    monkeypatch.setattr(roundtrip, "_validate_armed", lambda manifest: s)
    monkeypatch.setattr(
        roundtrip, "_issue_and_execute",
        lambda sess, operation, params, token: calls.append(("target", operation, params, token)),
    )
    monkeypatch.setattr(roundtrip, "_verify_primary", lambda sess, desired: calls.append(("target-verified", desired)))
    monkeypatch.setattr(roundtrip, "_run_recovery", lambda sess, token: calls.append(("recovery", token)))
    monkeypatch.setattr(roundtrip, "_disarm_and_verify", lambda sess: calls.append(("disarm",)))
    roundtrip.main()
    assert calls == [
        ("target", "light.set_brightness", {"brightness": 50}, "secret"),
        ("target-verified", 50),
        ("recovery", "secret"),
        ("disarm",),
    ]


def test_recovery_continues_to_power_restore_after_brightness_execute_error(monkeypatch):
    calls = []
    def fake_issue(sess, operation, params, token):
        calls.append((operation, params))
        if operation == "light.set_brightness":
            raise RuntimeError("post-write verification failed")
    monkeypatch.setattr(roundtrip, "_issue_and_execute", fake_issue)
    monkeypatch.setattr(roundtrip, "_verify_baseline", lambda sess: calls.append(("verified", {})))
    roundtrip._run_recovery(session(), "secret")
    assert calls == [
        ("light.set_brightness", {"brightness": 72}),
        ("power.set", {"on": False}),
        ("verified", {}),
    ]
