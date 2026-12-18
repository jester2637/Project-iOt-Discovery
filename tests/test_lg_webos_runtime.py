import asyncio
import json
from pathlib import Path

import pytest

from iot_discovery import lg_webos_runtime as lg
from iot_discovery.models import DeviceRecord


class FakeSocket:
    def __init__(self, responses):
        self.responses = [json.dumps(item) for item in responses]
        self.sent = []
        self.closed = False

    async def send(self, value):
        self.sent.append(json.loads(value))

    async def recv(self):
        if not self.responses:
            raise RuntimeError("no response")
        return self.responses.pop(0)

    async def close(self):
        self.closed = True


def lg_device():
    return DeviceRecord(
        id="lg-1", names={"LG webOS TV 0A40"}, vendor="LG", model="UT8000AUA",
        ip_addresses={"192.168.99.149"}, capabilities={"media.upnp_renderer"},
    )


def test_credential_status_reads_systemd_credentials(monkeypatch, tmp_path):
    (tmp_path / "lg_webos_client_key").write_text("secret-key", encoding="utf-8")
    (tmp_path / "lg_webos_cert_sha256").write_text("ab" * 32, encoding="utf-8")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    status = lg.current_lg_webos_credential_status()
    assert status.configured is True
    assert status.client_key_configured is True
    assert status.certificate_pin_configured is True
    assert status.source == "systemd_credentials"


def test_invalid_certificate_pin_is_fail_closed():
    with pytest.raises(ValueError):
        lg.normalize_certificate_sha256("not-a-fingerprint")


def test_read_only_allowlist_rejects_mutating_uri():
    socket = FakeSocket([])
    with pytest.raises(ValueError, match="read-only allowlist"):
        asyncio.run(lg._request_read_only(socket, "x", "ssap://audio/setVolume", 1.0))
    assert socket.sent == []


def test_lg_read_state_registers_existing_key_then_reads_only(monkeypatch):
    pin = "11" * 32
    socket = FakeSocket([
        {"type": "registered", "payload": {"client-key": "key-1"}},
        {"type": "response", "payload": {"volumeStatus": {"volume": 33, "mute": False}}},
        {"type": "response", "payload": {"mute": True}},
        {"type": "response", "payload": {"state": "Active"}},
        {"type": "response", "payload": {"appId": "netflix"}},
    ])

    async def fake_open(ip, expected_pin, timeout):
        assert ip == "192.168.99.149"
        assert expected_pin == pin
        return "wss://192.168.99.149:3001/", pin, socket

    monkeypatch.setattr(lg, "_open_pinned", fake_open)
    monkeypatch.setattr(lg, "_credential_values", lambda device=None: ("key-1", pin, "test"))
    state = asyncio.run(lg.read_lg_webos_state(lg_device()))
    assert state.verified is True
    assert state.registered is True
    assert state.volume == 33
    assert state.muted is True
    assert state.power_on is True
    assert state.current_app_id == "netflix"
    assert socket.closed is True
    uris = [item.get("uri") for item in socket.sent if item.get("type") == "request"]
    assert set(uris) == lg._READ_ONLY_URIS
    assert all("set" not in str(uri).lower() for uri in uris)


def test_existing_key_that_prompts_is_not_repaired_automatically(monkeypatch):
    pin = "22" * 32
    socket = FakeSocket([
        {"type": "response", "payload": {"pairingType": "PROMPT"}},
    ])
    async def fake_open(*args, **kwargs):
        return "wss://192.168.99.149:3001/", pin, socket
    monkeypatch.setattr(lg, "_open_pinned", fake_open)
    monkeypatch.setattr(lg, "_credential_values", lambda device=None: ("old-key", pin, "test"))
    state = asyncio.run(lg.read_lg_webos_state(lg_device()))
    assert state.verified is False
    assert state.error == "LGWebOSPairingRequired"
    assert len(socket.sent) == 1
    assert socket.sent[0]["type"] == "register"


def test_pairing_uses_minimal_unsigned_manifest(monkeypatch):
    pin = "33" * 32
    socket = FakeSocket([
        {"type": "response", "payload": {"pairingType": "PROMPT"}},
        {"type": "registered", "payload": {"client-key": "new-key"}},
    ])
    async def fake_open(ip, expected_pin, timeout):
        return f"wss://{ip}:3001/", pin, socket
    monkeypatch.setattr(lg, "_open_pinned", fake_open)
    result = asyncio.run(lg.pair_lg_webos_client(
        "192.168.99.149", pin, timeout=1.0, pairing_timeout=1.0
    ))
    assert result.paired is True
    assert result.prompt_seen is True
    assert result.client_key == "new-key"
    register = socket.sent[0]
    manifest = register["payload"]["manifest"]
    assert manifest == {
        "manifestVersion": 1,
        "permissions": ["READ_APP_STATUS", "READ_POWER_STATE", "CONTROL_AUDIO"],
    }
    assert "signatures" not in manifest
    assert "client-key" not in register["payload"]


def test_per_device_systemd_credentials_override_legacy_and_isolate_devices(monkeypatch, tmp_path):
    legacy_key = tmp_path / "lg_webos_client_key"
    legacy_pin = tmp_path / "lg_webos_cert_sha256"
    legacy_key.write_text("legacy-key", encoding="utf-8")
    legacy_pin.write_text("aa" * 32, encoding="utf-8")
    (tmp_path / "lg_webos_client_key_lg-1").write_text("device-key", encoding="utf-8")
    (tmp_path / "lg_webos_cert_sha256_lg-1").write_text("bb" * 32, encoding="utf-8")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    configured = lg_device()
    configured.id = "lg-1"
    other = lg_device()
    other.id = "lg-2"

    assert lg._credential_values(configured) == (
        "device-key", "bb" * 32, "systemd_credentials_device",
    )
    assert lg._credential_values(other) == (
        "", "", "systemd_credentials_device_unconfigured",
    )


def test_aggregate_status_reports_per_device_mode(monkeypatch, tmp_path):
    (tmp_path / "lg_webos_client_key_lg-1").write_text("device-key", encoding="utf-8")
    (tmp_path / "lg_webos_cert_sha256_lg-1").write_text("cc" * 32, encoding="utf-8")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    status = lg.current_lg_webos_credential_status()
    assert status.configured is True
    assert status.source == "systemd_credentials_per_device"
    assert status.per_device_configured_count == 1
    assert status.per_device_device_ids == ["lg-1"]

    target = lg_device()
    target.id = "lg-1"
    target_status = lg.current_lg_webos_credential_status(target)
    assert target_status.configured is True
    assert target_status.source == "systemd_credentials_device"


def test_unconfigured_device_in_per_device_mode_never_opens_websocket(monkeypatch, tmp_path):
    (tmp_path / "lg_webos_client_key_lg-1").write_text("device-key", encoding="utf-8")
    (tmp_path / "lg_webos_cert_sha256_lg-1").write_text("dd" * 32, encoding="utf-8")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))

    target = lg_device()
    target.id = "lg-2"

    async def forbidden_open(*args, **kwargs):
        raise AssertionError("Unconfigured LG must not receive a pairing or read connection")

    monkeypatch.setattr(lg, "_open_pinned", forbidden_open)
    state = asyncio.run(lg.read_lg_webos_state(target))
    assert state.verified is False
    assert state.registered is False
    assert state.error == "credentials_not_configured"


@pytest.mark.parametrize("artifact", ["lg_webos_client_key_lg-1", "lg_webos_cert_sha256_lg-1"])
@pytest.mark.parametrize("fallback", ["systemd", "files", "environment"])
def test_incomplete_device_credentials_block_all_legacy_fallbacks(monkeypatch, tmp_path, artifact, fallback):
    creds = tmp_path / "credentials"
    creds.mkdir()
    (creds / artifact).write_text("aa" * 32)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(creds))
    if fallback == "systemd":
        (creds / "lg_webos_client_key").write_text("legacy-key")
        (creds / "lg_webos_cert_sha256").write_text("bb" * 32)
    elif fallback == "files":
        key = tmp_path / "key"
        pin = tmp_path / "pin"
        key.write_text("legacy-key")
        pin.write_text("bb" * 32)
        monkeypatch.setenv("IOT_DISCOVERY_LG_WEBOS_CLIENT_KEY_FILE", str(key))
        monkeypatch.setenv("IOT_DISCOVERY_LG_WEBOS_CERT_SHA256_FILE", str(pin))
    else:
        monkeypatch.setenv("IOT_DISCOVERY_LG_WEBOS_CLIENT_KEY", "legacy-key")
        monkeypatch.setenv("IOT_DISCOVERY_LG_WEBOS_CERT_SHA256", "bb" * 32)

    attempts = []
    async def forbidden_open(*args, **kwargs):
        attempts.append(args)
        raise AssertionError("Incomplete credential must not open a connection")
    monkeypatch.setattr(lg, "_open_pinned", forbidden_open)
    for device_id in ("lg-1", "lg-2"):
        device = lg_device()
        device.id = device_id
        assert not lg.current_lg_webos_credential_status(device).configured
        state = asyncio.run(lg.read_lg_webos_state(device))
        assert state.error == "credentials_not_configured"
    assert attempts == []
    status = lg.current_lg_webos_credential_status()
    assert not status.configured
    assert status.source == "systemd_credentials_per_device"
    assert status.per_device_device_ids == []


@pytest.mark.parametrize("key,pin", [("", "cc" * 32), ("key", ""), ("key", "invalid")])
def test_aggregate_status_excludes_invalid_device_pairs(monkeypatch, tmp_path, key, pin):
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    (tmp_path / "lg_webos_client_key_lg-1").write_text(key)
    (tmp_path / "lg_webos_cert_sha256_lg-1").write_text(pin)
    status = lg.current_lg_webos_credential_status()
    assert not status.configured
    assert status.per_device_configured_count == 0
    assert status.per_device_device_ids == []
    (tmp_path / "lg_webos_client_key_lg-2").write_text("valid-key")
    (tmp_path / "lg_webos_cert_sha256_lg-2").write_text("dd" * 32)
    status = lg.current_lg_webos_credential_status()
    assert status.configured
    assert status.per_device_configured_count == 1
    assert status.per_device_device_ids == ["lg-2"]


@pytest.mark.parametrize("raw,expected", [
    ("Active", True), (" active ", True), ("Power Off", False),
    ("Suspend", False), ("Active Standby", False), ("Unknown", None),
    ("Starting", None), ("", None), (None, None), (True, None),
])
def test_power_state_only_normalizes_known_values(raw, expected):
    assert lg._power_on(raw) is expected


@pytest.mark.parametrize("power_response,expected", [
    ({"type": "error", "error": "401 insufficient permissions private-key"}, "ssap_error_401"),
    ({"type": "error", "error": "404 no such service private-key"}, "ssap_error_404"),
    ({"type": "error", "error": "private-key"}, "request_failed"),
    ({"type": "response", "payload": {"returnValue": False, "errorCode": 403, "errorText": "private-key", "state": "Active"}}, "ssap_error_403"),
    ({"type": "response", "payload": {"returnValue": False, "errorCode": "private-key", "state": "Active"}}, "request_failed"),
])
def test_partial_read_preserves_safe_error_codes_and_successful_fields(monkeypatch, power_response, expected):
    socket = FakeSocket([
        {"type": "registered", "payload": {"client-key": "key"}},
        {"type": "response", "payload": {"volume": 14}},
        {"type": "response", "payload": {"mute": False}},
        power_response,
        {"type": "response", "payload": {"appId": "app"}},
    ])
    async def fake_open(*args, **kwargs):
        return "wss://192.168.99.149:3001/", "ab" * 32, socket
    monkeypatch.setattr(lg, "_open_pinned", fake_open)
    monkeypatch.setattr(lg, "_credential_values", lambda device=None: ("key", "ab" * 32, "test"))
    state = asyncio.run(lg.read_lg_webos_state(lg_device()))
    assert state.verified and state.registered
    assert state.volume == 14 and state.muted is False
    assert state.current_app_id == "app"
    assert state.power_on is None and state.power_state is None
    assert state.errors == {"power": expected}
    assert "private-key" not in state.model_dump_json()
    assert socket.closed
