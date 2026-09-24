import asyncio

import pytest

from iot_discovery import kasa_runtime
from iot_discovery.kasa_runtime import KasaCredentialsNotConfigured, KasaReadFailure, read_kasa_state
from iot_discovery.models import DeviceRecord


class FakeProtocol:
    async def close(self):
        return None


class FakeFeature:
    value = 42


class FakeDevice:
    mac = "48:22:54:aa:bb:cc"
    model = "HS220"
    is_on = True
    features = {"brightness": FakeFeature()}
    protocol = FakeProtocol()
    updated = False

    async def update(self):
        self.updated = True


def _device() -> DeviceRecord:
    return DeviceRecord(
        id="kasa-1",
        names={"Kasa Test"},
        ip_addresses={"192.168.1.44"},
        mac_addresses={"48:22:54:aa:bb:cc"},
        capabilities={"kasa.local", "kasa.dimmer"},
        model="HS220",
        device_type="smart_switch",
        category="smart_home",
    )


def test_kasa_state_fails_before_network_without_credentials(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_KASA_USERNAME", raising=False)
    monkeypatch.delenv("IOT_DISCOVERY_KASA_PASSWORD", raising=False)

    async def should_not_run(*args, **kwargs):
        raise AssertionError("network discovery must not run without credentials")

    monkeypatch.setattr(kasa_runtime.Discover, "discover_single", should_not_run)
    with pytest.raises(KasaCredentialsNotConfigured):
        asyncio.run(read_kasa_state(_device(), timeout=1.0))


def test_kasa_state_reads_only_after_authenticated_update(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "not-a-real-secret")
    fake = FakeDevice()

    async def fake_single(host, **kwargs):
        assert host == "192.168.1.44"
        assert kwargs["credentials"].username == "user@example.com"
        return fake

    monkeypatch.setattr(kasa_runtime.Discover, "discover_single", fake_single)
    state = asyncio.run(read_kasa_state(_device(), timeout=1.0))
    assert fake.updated is True
    assert state.read_only is True
    assert state.is_on is True
    assert state.brightness == 42
    assert state.model == "HS220"


def test_kasa_state_rejects_mismatched_identity_before_update(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "not-a-real-secret")
    fake = FakeDevice()
    fake.mac = "00:11:22:33:44:55"

    async def fake_single(host, **kwargs):
        return fake

    monkeypatch.setattr(kasa_runtime.Discover, "discover_single", fake_single)
    with pytest.raises(KasaReadFailure) as excinfo:
        asyncio.run(read_kasa_state(_device(), timeout=1.0))
    assert excinfo.value.category == "identity"
    assert excinfo.value.reason == "identity_mismatch"
    assert excinfo.value.as_dict()["message"] == "Kasa device identity did not match the registry record."
    assert fake.updated is False


@pytest.fixture(autouse=True)
def _clear_external_credential_sources(monkeypatch):
    for name in (
        "CREDENTIALS_DIRECTORY",
        "IOT_DISCOVERY_KASA_USERNAME_FILE",
        "IOT_DISCOVERY_KASA_PASSWORD_FILE",
    ):
        monkeypatch.delenv(name, raising=False)


def test_systemd_credentials_take_precedence_over_environment(monkeypatch, tmp_path):
    (tmp_path / "kasa_username").write_text("file-user@example.com\n")
    (tmp_path / "kasa_password").write_text("file-secret\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "env-user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "env-secret")
    status = kasa_runtime.current_kasa_credential_status()
    credentials = kasa_runtime._credentials_from_provider()
    assert status.configured is True
    assert status.source == "systemd_credentials"
    assert credentials.username == "file-user@example.com"
    assert credentials.password == "file-secret"


def test_partial_systemd_credentials_do_not_mix_with_environment(monkeypatch, tmp_path):
    (tmp_path / "kasa_username").write_text("file-user@example.com\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "env-user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "env-secret")
    status = kasa_runtime.current_kasa_credential_status()
    assert status.source == "systemd_credentials"
    assert status.configured is False
    assert status.username_configured is True
    assert status.password_configured is False
    with pytest.raises(KasaCredentialsNotConfigured):
        kasa_runtime._credentials_from_provider()


def test_explicit_secret_files_are_supported(monkeypatch, tmp_path):
    username_path = tmp_path / "username"
    password_path = tmp_path / "password"
    username_path.write_text("file-user@example.com")
    password_path.write_text("file-secret")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME_FILE", str(username_path))
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD_FILE", str(password_path))
    status = kasa_runtime.current_kasa_credential_status()
    assert status.configured is True
    assert status.source == "files"
    assert kasa_runtime._credentials_from_provider().username == "file-user@example.com"


def test_unconfigured_credentials_report_none_source(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_KASA_USERNAME", raising=False)
    monkeypatch.delenv("IOT_DISCOVERY_KASA_PASSWORD", raising=False)
    status = kasa_runtime.current_kasa_credential_status()
    assert status.configured is False
    assert status.source == "none"


def test_authentication_error_is_sanitized():
    exc = kasa_runtime.AuthenticationError("raw-secret-material-must-not-leak")
    failure = kasa_runtime._safe_library_failure(exc)
    payload = failure.as_dict()
    assert payload["category"] == "authentication"
    assert payload["reason"] == "authentication_failed"
    assert payload["message"] == "Kasa device authentication failed."
    assert "raw-secret-material-must-not-leak" not in str(payload)
