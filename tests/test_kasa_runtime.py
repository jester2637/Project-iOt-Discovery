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
    alias = "Kitchen Dimmer"
    is_on = True
    features = {"brightness": FakeFeature()}
    sys_info = {"brightness": 37}
    protocol = FakeProtocol()
    updated = False

    async def update(self):
        self.updated = True

    async def _query_helper(self, target, cmd, arg=None):
        if (target, cmd) == ("system", "get_sysinfo"):
            return {
                "alias": self.alias, "model": self.model, "relay_state": int(self.is_on),
                "brightness": self.sys_info.get("brightness", 37),
            }
        raise AssertionError((target, cmd, arg))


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
    assert state.alias == "Kitchen Dimmer"
    assert state.model == "HS220"


def test_brightness_falls_back_to_authenticated_sys_info():
    fake = FakeDevice()
    fake.features = {}
    fake.sys_info = {"brightness": 37}
    assert kasa_runtime._brightness_from_device(fake) == 37


def test_alias_is_trimmed_and_empty_alias_is_ignored():
    fake = FakeDevice()
    fake.alias = "  Hallway  "
    assert kasa_runtime._alias_from_device(fake) == "Hallway"
    fake.alias = "   "
    assert kasa_runtime._alias_from_device(fake) is None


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


class FakeDiscoveryConfig:
    def to_dict(self):
        return {
            "connection_type": {
                "device_family": "IOT.SMARTPLUGSWITCH",
                "encryption_type": "KLAP",
                "login_version": 2,
                "https": False,
                "http_port": 80,
            }
        }


class FakeDiscoveryDevice:
    mac = "48:22:54:aa:bb:cc"
    config = FakeDiscoveryConfig()
    protocol = FakeProtocol()


def _v2_device() -> DeviceRecord:
    device = _device()
    device.metadata = {
        "kasa": {
            "connection_type": {
                "device_family": "IOT.SMARTPLUGSWITCH",
                "encryption_type": "KLAP",
                "login_version": 2,
                "https": False,
                "http_port": 80,
            }
        }
    }
    return device


def test_klap_v2_selection_is_narrow():
    assert kasa_runtime._requires_klap_v2({
        "device_family": "IOT.SMARTPLUGSWITCH", "encryption_type": "KLAP", "login_version": 2
    }) is True
    assert kasa_runtime._requires_klap_v2({
        "device_family": "IOT.SMARTPLUGSWITCH", "encryption_type": "KLAP", "login_version": 1
    }) is False
    assert kasa_runtime._requires_klap_v2({
        "device_family": "SMART.KASAPLUG", "encryption_type": "KLAP", "login_version": 2
    }) is False


def test_registry_klap_metadata_does_not_pin_current_read_transport(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "not-a-real-secret")
    fake_state = FakeDevice()
    calls = []

    async def fake_single(host, **kwargs):
        calls.append(kwargs)
        assert kwargs["credentials"].username == "user@example.com"
        return fake_state

    monkeypatch.setattr(kasa_runtime.Discover, "discover_single", fake_single)
    state = asyncio.run(read_kasa_state(_v2_device(), timeout=1.0))
    assert len(calls) == 1
    assert fake_state.updated is True
    assert state.is_on is True
    assert state.brightness == 42


def test_current_protocol_unexpected_runtime_error_is_sanitized(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "not-a-real-secret")

    async def fake_single(*args, **kwargs):
        raise TypeError("raw-sensitive-context-must-not-leak")

    monkeypatch.setattr(kasa_runtime.Discover, "discover_single", fake_single)
    with pytest.raises(KasaReadFailure) as excinfo:
        asyncio.run(read_kasa_state(_v2_device(), timeout=1.0))
    payload = excinfo.value.as_dict()
    assert payload["category"] == "internal"
    assert payload["reason"] == "unexpected_runtime_error"
    assert payload["code"] == "TypeError"
    assert "raw-sensitive-context-must-not-leak" not in str(payload)


def test_registry_klap_metadata_still_rejects_current_identity_mismatch(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "not-a-real-secret")
    fake = FakeDevice()
    fake.mac = "00:11:22:33:44:55"

    async def fake_single(host, **kwargs):
        return fake

    monkeypatch.setattr(kasa_runtime.Discover, "discover_single", fake_single)
    with pytest.raises(KasaReadFailure) as excinfo:
        asyncio.run(read_kasa_state(_v2_device(), timeout=1.0))
    assert excinfo.value.reason == "identity_mismatch"
    assert fake.updated is False


def test_klap_v2_builder_uses_v2_transport():
    connection = {
        "device_family": "IOT.SMARTPLUGSWITCH",
        "encryption_type": "KLAP",
        "login_version": 2,
        "https": False,
        "http_port": 80,
    }
    credentials = kasa_runtime.Credentials(username="user@example.com", password="not-a-real-secret")

    async def build_and_check():
        device = kasa_runtime._build_klap_v2_device("192.0.2.44", credentials, 1, connection)
        assert type(device.protocol._transport).__name__ == "KlapTransportV2"
        assert device.protocol._transport._config.connection_type.login_version == 2
        await device.protocol.close()

    asyncio.run(build_and_check())


def test_klap_v2_builder_uses_dimmer_runtime_when_registry_marks_dimmer():
    connection = {
        "device_family": "IOT.SMARTPLUGSWITCH",
        "encryption_type": "KLAP",
        "login_version": 2,
        "https": False,
        "http_port": 80,
    }
    credentials = kasa_runtime.Credentials(username="user@example.com", password="not-a-real-secret")

    async def build_and_check():
        device = kasa_runtime._build_klap_v2_device(
            "192.0.2.45", credentials, 1, connection, dimmer=True
        )
        assert isinstance(device, kasa_runtime.IotDimmer)
        assert type(device.protocol._transport).__name__ == "KlapTransportV2"
        await device.protocol.close()

    asyncio.run(build_and_check())


def test_klap_v2_raw_brightness_uses_single_dimmer_query_and_basic_read(monkeypatch):
    device = _v2_device()
    calls = []

    class RawDevice:
        protocol = FakeProtocol()
        async def _query_helper(self, target, cmd, arg=None):
            calls.append((target, cmd, arg))
            return {}

    async def fake_open(*args, **kwargs):
        return RawDevice()

    async def fake_sysinfo(*args, **kwargs):
        calls.append(("system", "get_sysinfo", None))
        return {"alias": "Kitchen Dimmer", "model": "HS220", "relay_state": 1, "brightness": 50}

    monkeypatch.setattr(kasa_runtime, "_open_verified_klap_v2_basic", fake_open)
    monkeypatch.setattr(kasa_runtime, "_read_verified_klap_v2_sysinfo", fake_sysinfo)
    state = asyncio.run(kasa_runtime._execute_verified_klap_v2_raw(
        device, "set_brightness", {"brightness": 50}, timeout=1.0
    ))
    assert calls == [
        ("smartlife.iot.dimmer", "set_brightness", {"brightness": 50}),
        ("system", "get_sysinfo", None),
    ]
    assert state.brightness == 50
    assert state.is_on is True


def test_cancelled_authenticated_update_closes_protocol(monkeypatch):
    monkeypatch.setenv('IOT_DISCOVERY_KASA_USERNAME', 'user@example.com')
    monkeypatch.setenv('IOT_DISCOVERY_KASA_PASSWORD', 'not-a-real-secret')

    async def scenario():
        entered = asyncio.Event()
        closed = []

        class Protocol:
            async def close(self):
                closed.append(True)

        class Device(FakeDevice):
            protocol = Protocol()

            async def update(self):
                entered.set()
                await asyncio.Future()

        async def discover(*args, **kwargs):
            return Device()

        monkeypatch.setattr(kasa_runtime.Discover, 'discover_single', discover)
        task = asyncio.create_task(read_kasa_state(_device()))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert closed == [True]

    asyncio.run(scenario())


@pytest.mark.parametrize('fail_at', ['discovery', 'initial_state'])
def test_read_failure_reports_stage_without_sensitive_details(monkeypatch, fail_at):
    monkeypatch.setenv('IOT_DISCOVERY_KASA_USERNAME', 'user@example.com')
    monkeypatch.setenv('IOT_DISCOVERY_KASA_PASSWORD', 'not-a-real-secret')

    class Device(FakeDevice):
        async def update(self):
            raise kasa_runtime.AuthenticationError('secret-must-not-leak')

    async def discover(*args, **kwargs):
        if fail_at == 'discovery':
            raise kasa_runtime.AuthenticationError('secret-must-not-leak')
        return Device()

    monkeypatch.setattr(kasa_runtime.Discover, 'discover_single', discover)
    with pytest.raises(KasaReadFailure) as error:
        asyncio.run(read_kasa_state(_device()))
    payload = error.value.as_dict()
    assert payload['stage'] == fail_at
    assert payload['category'] == 'authentication'
    assert 'secret-must-not-leak' not in str(payload)


def test_fresh_iot_klap_v2_replaces_library_v1_before_update(monkeypatch):
    monkeypatch.setenv('IOT_DISCOVERY_KASA_USERNAME', 'user@example.com')
    monkeypatch.setenv('IOT_DISCOVERY_KASA_PASSWORD', 'not-a-real-secret')
    calls = []

    class Probe(FakeDiscoveryDevice):
        async def update(self):
            raise AssertionError('Wrong library-selected transport must never authenticate')

    class Protocol:
        async def close(self):
            calls.append('probe_closed')

    probe = Probe()
    probe.protocol = Protocol()
    corrected = FakeDevice()

    async def discover(*args, **kwargs):
        return probe

    def build(host, credentials, timeout, connection, *, dimmer):
        assert calls == ['probe_closed']
        assert connection['login_version'] == 2
        assert dimmer is True
        calls.append('built_v2')
        return corrected

    monkeypatch.setattr(kasa_runtime.Discover, 'discover_single', discover)
    monkeypatch.setattr(kasa_runtime, '_build_klap_v2_device', build)
    state = asyncio.run(read_kasa_state(_device()))
    assert corrected.updated is True
    assert state.is_on is True
    assert calls == ['probe_closed', 'built_v2']


def test_fresh_v2_identity_mismatch_never_builds_transport(monkeypatch):
    monkeypatch.setenv('IOT_DISCOVERY_KASA_USERNAME', 'user@example.com')
    monkeypatch.setenv('IOT_DISCOVERY_KASA_PASSWORD', 'not-a-real-secret')
    probe = FakeDiscoveryDevice()
    probe.mac = '00:11:22:33:44:55'

    async def discover(*args, **kwargs):
        return probe

    def forbidden(*args, **kwargs):
        raise AssertionError('Cannot build transport for wrong identity')

    monkeypatch.setattr(kasa_runtime.Discover, 'discover_single', discover)
    monkeypatch.setattr(kasa_runtime, '_build_klap_v2_device', forbidden)
    with pytest.raises(KasaReadFailure, match='identity'):
        asyncio.run(read_kasa_state(_device()))


def test_cancelled_authenticated_update_bounds_hanging_protocol_close(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "not-a-real-secret")
    monkeypatch.setattr(kasa_runtime, "KASA_PROTOCOL_CLOSE_TIMEOUT_SECONDS", 0.02)

    async def scenario():
        entered_update = asyncio.Event()
        entered_close = asyncio.Event()

        class Protocol:
            async def close(self):
                entered_close.set()
                await asyncio.Future()

        class Device(FakeDevice):
            protocol = Protocol()

            async def update(self):
                entered_update.set()
                await asyncio.Future()

        async def discover(*args, **kwargs):
            return Device()

        monkeypatch.setattr(kasa_runtime.Discover, "discover_single", discover)
        task = asyncio.create_task(read_kasa_state(_device()))
        await entered_update.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=0.25)
        assert entered_close.is_set()

    asyncio.run(scenario())


def test_successful_read_bounds_hanging_protocol_close(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "not-a-real-secret")
    monkeypatch.setattr(kasa_runtime, "KASA_PROTOCOL_CLOSE_TIMEOUT_SECONDS", 0.02)

    class Protocol:
        async def close(self):
            await asyncio.Future()

    class Device(FakeDevice):
        protocol = Protocol()

    async def discover(*args, **kwargs):
        return Device()

    monkeypatch.setattr(kasa_runtime.Discover, "discover_single", discover)
    state = asyncio.run(asyncio.wait_for(read_kasa_state(_device()), timeout=0.25))
    assert state.device_id == _device().id
