import asyncio

import pytest

from iot_discovery import kasa_runtime
from iot_discovery.control_authorization import ControlAuthorization
from iot_discovery.kasa_runtime import execute_kasa_command
from iot_discovery.models import DeviceRecord


class FakeProtocol:
    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True


class FakeBrightness:
    def __init__(self, value=25):
        self.value = value




class FakeLight:
    def __init__(self, device):
        self.device = device

    def has_feature(self, name):
        return name == "brightness"

    async def set_brightness(self, value, *, transition=None):
        self.device.calls.append(("set_brightness", value))
        self.device.features["brightness"].value = value
        self.device.sys_info["brightness"] = value


class FakeKasaDevice:
    mac = "48:22:54:aa:bb:cc"
    model = "HS220"
    alias = "Test Kasa"

    def __init__(self):
        self.is_on = False
        self.features = {"brightness": FakeBrightness(25)}
        self.sys_info = {"brightness": 25}
        self.protocol = FakeProtocol()
        self.calls = []
        self.updated = 0
        self.modules = {kasa_runtime.Module.Light: FakeLight(self)}

    async def update(self):
        self.updated += 1

    async def turn_on(self):
        self.calls.append(("turn_on", None))
        self.is_on = True

    async def turn_off(self):
        self.calls.append(("turn_off", None))
        self.is_on = False


def kasa_device(*, dimmer=False):
    caps = {"kasa.local", "power.switch"}
    if dimmer:
        caps.add("kasa.dimmer")
    return DeviceRecord(
        id="kasa-1",
        names={"Test Kasa"},
        ip_addresses={"192.0.2.50"},
        mac_addresses={"48:22:54:aa:bb:cc"},
        capabilities=caps,
        model="HS220",
        category="smart_home",
    )


def allowed(operation):
    return ControlAuthorization(
        device_id="kasa-1",
        adapter_id="kasa-local",
        operation=operation,
        allowed=True,
        token_configured=True,
        token_valid=True,
        policy_enabled=True,
        device_allowed=True,
        adapter_allowed=True,
        operation_allowed=True,
    )


def enable_policy(monkeypatch, operation):
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "kasa-local")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", operation)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", "kasa-1")


def test_kasa_write_gate_blocks_before_network(monkeypatch):
    enable_policy(monkeypatch, "power.set")
    monkeypatch.delenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", raising=False)

    async def should_not_open(*args, **kwargs):
        raise AssertionError("network access must not occur while provider gate is closed")

    monkeypatch.setattr(kasa_runtime, "_open_verified_kasa_device", should_not_open)
    with pytest.raises(PermissionError, match="provider gate"):
        asyncio.run(
            execute_kasa_command(
                kasa_device(), "power.set", {"on": True},
                authorization=allowed("power.set"),
            )
        )


def test_kasa_power_write_executes_only_after_gate_and_authorization(monkeypatch):
    enable_policy(monkeypatch, "power.set")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    fake = FakeKasaDevice()

    async def fake_open(*args, **kwargs):
        return fake

    monkeypatch.setattr(kasa_runtime, "_open_verified_kasa_device", fake_open)
    result = asyncio.run(
        execute_kasa_command(
            kasa_device(), "power.set", {"on": True},
            authorization=allowed("power.set"),
        )
    )
    assert result.executed is True
    assert result.method == "turn_on"
    assert result.state is not None and result.state.is_on is True
    assert fake.calls == [("turn_on", None)]
    assert fake.updated == 1
    assert fake.protocol.closed is True


def test_kasa_brightness_write_uses_normalized_value(monkeypatch):
    enable_policy(monkeypatch, "light.set_brightness")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "true")
    fake = FakeKasaDevice()

    async def fake_open(*args, **kwargs):
        return fake

    monkeypatch.setattr(kasa_runtime, "_open_verified_kasa_device", fake_open)
    result = asyncio.run(
        execute_kasa_command(
            kasa_device(dimmer=True), "light.set_brightness", {"level": 67},
            authorization=allowed("light.set_brightness"),
        )
    )
    assert result.executed is True
    assert result.method == "set_brightness"
    assert result.state is not None and result.state.brightness == 67
    assert fake.calls == [("set_brightness", 67)]


def test_kasa_write_rejects_mismatched_authorization_before_network(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    wrong = allowed("power.set").model_copy(update={"adapter_id": "upnp-av"})

    async def should_not_open(*args, **kwargs):
        raise AssertionError("network access must not occur for mismatched authorization")

    monkeypatch.setattr(kasa_runtime, "_open_verified_kasa_device", should_not_open)
    with pytest.raises(PermissionError, match="different adapter"):
        asyncio.run(
            execute_kasa_command(
                kasa_device(), "power.set", {"on": True}, authorization=wrong
            )
        )


def test_kasa_runtime_rechecks_global_policy_before_network(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "0")

    async def should_not_open(*args, **kwargs):
        raise AssertionError("network access must not occur while global control is disabled")

    monkeypatch.setattr(kasa_runtime, "_open_verified_kasa_device", should_not_open)
    with pytest.raises(PermissionError, match="disabled by default"):
        asyncio.run(
            execute_kasa_command(
                kasa_device(), "power.set", {"on": True},
                authorization=allowed("power.set"),
            )
        )


@pytest.mark.parametrize('fail_at', ['write', 'state_confirmation'])
def test_command_failure_stage_never_repeats_write(monkeypatch, fail_at):
    enable_policy(monkeypatch, 'power.set')
    monkeypatch.setenv('IOT_DISCOVERY_KASA_WRITE_ENABLED', '1')

    class Device(FakeKasaDevice):
        async def turn_on(self):
            await super().turn_on()
            if fail_at == 'write':
                raise kasa_runtime.KasaTimeoutError('private-transport-detail')

        async def update(self):
            raise kasa_runtime.KasaTimeoutError('private-transport-detail')

    device = Device()

    async def open_device(*args, **kwargs):
        return device

    monkeypatch.setattr(kasa_runtime, '_open_verified_kasa_device', open_device)
    with pytest.raises(kasa_runtime.KasaReadFailure) as error:
        asyncio.run(execute_kasa_command(
            kasa_device(), 'power.set', {'on': True}, authorization=allowed('power.set'),
        ))
    assert error.value.as_dict()['stage'] == fail_at
    assert 'private-transport-detail' not in str(error.value.as_dict())
    assert device.calls == [('turn_on', None)]
    assert device.protocol.closed is True
