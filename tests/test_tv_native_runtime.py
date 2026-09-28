import asyncio

from iot_discovery import tv_native_runtime
from iot_discovery.models import DeviceRecord


def samsung_device():
    return DeviceRecord(
        id="samsung-1", names={"Samsung TU7000 55 TV"}, vendor="Samsung",
        model="UTU7000_KA", category="media",
        ip_addresses={"192.168.99.132"}, capabilities={"media.upnp_renderer"},
    )


def lg_device():
    return DeviceRecord(
        id="lg-1", names={"LG webOS TV 0A40"}, vendor="LG Electronics",
        model="UT8000AUA", category="media",
        ip_addresses={"192.168.99.149"}, capabilities={"media.upnp_renderer"},
    )


def test_samsung_state_uses_only_read_only_info_endpoint(monkeypatch):
    async def fake_fetch(ip, timeout):
        assert ip == "192.168.99.132"
        return "http://192.168.99.132:8001/api/v2/", {
            "device": {
                "type": "Samsung SmartTV", "description": "Samsung DTV RCR",
                "PowerState": "on", "TokenAuthSupport": "true",
                "modelName": "UN55TU7000", "OS": "Tizen",
            }
        }
    monkeypatch.setattr(tv_native_runtime, "_fetch_samsung_info", fake_fetch)
    state = asyncio.run(tv_native_runtime.read_samsung_tv_state(samsung_device()))
    assert state.verified is True
    assert state.power_on is True
    assert state.token_auth_supported is True
    assert state.model_name == "UN55TU7000"
    assert state.read_only is True


def test_samsung_probe_never_attempts_authorization(monkeypatch):
    async def fake_read(*args, **kwargs):
        return tv_native_runtime.SamsungTVInfoState(
            verified=True, endpoint="http://tv:8001/api/v2/", power_on=True,
            token_auth_supported=True, model_name="TU7000", os="Tizen",
        )
    monkeypatch.setattr(tv_native_runtime, "read_samsung_tv_state", fake_read)
    probe = asyncio.run(tv_native_runtime.probe_samsung_tv(samsung_device()))
    assert probe.status.value == "verified"
    assert probe.read_only is True
    assert probe.details["authorization_attempted"] is False


def test_lg_probe_reports_verified_endpoint_without_registration(monkeypatch):
    async def fake_read(*args, **kwargs):
        return tv_native_runtime.LGWebOSEndpointState(
            verified=True, endpoint="wss://192.168.99.149:3001/",
            certificate_sha256="a" * 64,
        )
    monkeypatch.setattr(tv_native_runtime, "read_lg_webos_endpoint", fake_read)
    probe = asyncio.run(tv_native_runtime.probe_lg_webos(lg_device()))
    assert probe.status.value == "verified"
    assert probe.read_only is True
    assert probe.details["authorization_required"] is True
    assert probe.details["registration_sent"] is False
    assert probe.details["pairing_attempted"] is False
    assert probe.details["certificate_sha256"] == "a" * 64


def test_vendor_fingerprint_mismatch_fails_closed():
    generic = DeviceRecord(id="tv-1", names={"Generic TV"}, ip_addresses={"192.168.1.5"})
    samsung = asyncio.run(tv_native_runtime.read_samsung_tv_state(generic))
    lg = asyncio.run(tv_native_runtime.read_lg_webos_endpoint(generic))
    assert samsung.verified is False
    assert samsung.error == "vendor_fingerprint_mismatch"
    assert lg.verified is False
    assert lg.error == "vendor_fingerprint_mismatch"
