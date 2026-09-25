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
        "target_value": 50, "guard_state": {"power.on": False},
    }


def test_guard_state_change_fails_closed():
    with pytest.raises(RuntimeError, match="Guard state changed unexpectedly"):
        roundtrip._assert_guard(session(), {"power.on": True, "light.brightness": 50})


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
    roundtrip._issue_and_execute(session(), {"brightness": 50}, "secret")
    grant = calls[0]
    execute = calls[1]
    assert grant[1]["headers"] == {"Authorization": "Bearer secret"}
    assert execute[1]["headers"] == {"X-Control-Grant": "one-time"}
    assert "Authorization" not in execute[1]["headers"]


def test_roundtrip_source_never_prints_control_token():
    source = (SCRIPTS / "safe_control_roundtrip.py").read_text(encoding="utf-8")
    assert "print(token" not in source
    assert "print(TOKEN" not in source


def test_successful_roundtrip_targets_then_restores_and_disarms(monkeypatch):
    s = session()
    calls = []
    monkeypatch.setattr(roundtrip.canary, "_require_root", lambda: None)
    monkeypatch.setattr(roundtrip.canary, "load_manifest", lambda: {"profile": {}, "session": s})
    monkeypatch.setattr(roundtrip.canary, "load_token", lambda: "secret")
    monkeypatch.setattr(roundtrip, "_validate_armed", lambda manifest: s)
    monkeypatch.setattr(
        roundtrip, "_transition",
        lambda sess, params, desired, token: calls.append((params, desired, token)),
    )
    monkeypatch.setattr(roundtrip, "_disarm_and_verify", lambda sess, baseline: calls.append(("disarm", baseline)))
    roundtrip.main()
    assert calls == [
        ({"brightness": 50}, 50, "secret"),
        ({"brightness": 72}, 72, "secret"),
        ("disarm", 72),
    ]
