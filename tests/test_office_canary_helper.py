from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "office_canary.py"
spec = spec_from_file_location("office_canary", SCRIPT)
assert spec and spec.loader
canary = module_from_spec(spec)
spec.loader.exec_module(canary)


def office_record():
    return {
        "id": canary.DEVICE_ID,
        "ip_addresses": [canary.EXPECTED_IP],
        "mac_addresses": [canary.EXPECTED_MAC],
        "model": canary.EXPECTED_MODEL,
        "capabilities": ["kasa.local", "power.switch"],
    }


def test_office_identity_is_pinned_exactly():
    canary._validate_identity(office_record())
    wrong = office_record()
    wrong["ip_addresses"] = ["192.168.99.250"]
    with pytest.raises(RuntimeError, match="IP mismatch"):
        canary._validate_identity(wrong)


def test_dropin_scopes_only_office_power_set():
    text = canary._dropin_text()
    assert "IOT_DISCOVERY_CONTROL_ENABLED=1" in text
    assert "IOT_DISCOVERY_KASA_WRITE_ENABLED=1" in text
    assert f"IOT_DISCOVERY_CONTROL_DEVICES={canary.DEVICE_ID}" in text
    assert "IOT_DISCOVERY_CONTROL_ADAPTERS=kasa-local" in text
    assert "IOT_DISCOVERY_CONTROL_OPERATIONS=power.set" in text
    assert "LoadCredential=control_token:" in text


def test_pre_activation_requires_fresh_on_to_off_transition():
    ready = {
        "identity_ready": True,
        "expected_ip_matches": True,
        "expected_mac_matches": True,
        "state_fresh": True,
        "current_value": True,
        "desired_value": False,
        "change_needed": True,
        "executor_implemented": True,
    }
    canary._validate_pre_activation(ready)
    ready["current_value"] = False
    with pytest.raises(RuntimeError, match="current_value"):
        canary._validate_pre_activation(ready)


def test_activation_helper_cannot_mint_or_execute():
    source = SCRIPT.read_text(encoding="utf-8")
    assert "/control-grant" not in source
    assert "/execute" not in source
    assert "X-Control-Grant" not in source


def test_post_activation_requires_exact_single_device_scope():
    readiness = {"activation_ready": True, "blockers": []}
    policy = {
        "allowed_devices": [canary.DEVICE_ID],
        "allowed_adapters": [canary.ADAPTER],
        "allowed_operations": [canary.OPERATION],
    }
    canary._validate_post_activation(readiness, policy)
    policy["allowed_devices"].append("another-device")
    with pytest.raises(RuntimeError, match="Office-only"):
        canary._validate_post_activation(readiness, policy)


def test_enable_rolls_back_if_post_activation_is_not_clean(monkeypatch, tmp_path):
    monkeypatch.setattr(canary, "CRED_DIR", tmp_path / "creds")
    monkeypatch.setattr(canary, "TOKEN_FILE", tmp_path / "creds" / "token")
    monkeypatch.setattr(canary, "DROPIN_DIR", tmp_path / "dropins")
    monkeypatch.setattr(canary, "DROPIN_FILE", tmp_path / "dropins" / "office.conf")
    monkeypatch.setattr(canary, "_require_root", lambda: None)
    monkeypatch.setattr(canary, "_run", lambda *args: None)
    monkeypatch.setattr(canary, "_device", office_record)
    monkeypatch.setattr(canary, "_validate_identity", lambda device: None)
    monkeypatch.setattr(canary, "_validate_pre_activation", lambda result: None)
    calls = {"restart": 0, "readiness": 0}
    monkeypatch.setattr(canary, "_restart", lambda: calls.__setitem__("restart", calls["restart"] + 1))
    def fake_readiness():
        calls["readiness"] += 1
        return {"activation_ready": False, "blockers": ["still blocked"]}

    monkeypatch.setattr(canary, "_readiness", fake_readiness)
    monkeypatch.setattr(canary, "_api", lambda path: {
        "allowed_devices": [canary.DEVICE_ID],
        "allowed_adapters": [canary.ADAPTER],
        "allowed_operations": [canary.OPERATION],
    })
    with pytest.raises(RuntimeError, match="readiness"):
        canary.enable()
    assert calls["restart"] == 2
    assert not canary.TOKEN_FILE.exists()
    assert not canary.DROPIN_FILE.exists()


def test_wait_for_api_tolerates_transient_connection_refusal(monkeypatch):
    calls = {"api": 0, "sleep": 0}

    def fake_api(path):
        assert path == "/health"
        calls["api"] += 1
        if calls["api"] < 3:
            raise canary.error.URLError("connection refused")
        return {"ok": True}

    monkeypatch.setattr(canary, "_api", fake_api)
    monkeypatch.setattr(
        canary.time, "sleep",
        lambda delay: calls.__setitem__("sleep", calls["sleep"] + 1),
    )
    canary._wait_for_api(timeout=1.0)
    assert calls == {"api": 3, "sleep": 2}
