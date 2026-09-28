from iot_discovery.capabilities import CapabilityStatus, build_capability_contract
from iot_discovery.models import DeviceRecord


def test_samsung_media_contract_is_planned_not_writable():
    device = DeviceRecord(
        id="tv-1",
        names={"Samsung TU7000 55 TV"},
        vendor="Samsung",
        model="UTU7000_KA",
        category="media",
        capabilities={"media.airplay", "media.upnp_renderer"},
    )
    contract = build_capability_contract(device)
    assert contract.writable is False
    assert any(item.id == "samsung-tv-websocket" for item in contract.adapters)
    remote = next(item for item in contract.capabilities if item.id == "media.remote")
    assert remote.status == CapabilityStatus.PLANNED


def test_govee_contract_exposes_planned_lighting_actions():
    device = DeviceRecord(id="light-1", names={"Govee_H617C_5505"}, category="lighting")
    contract = build_capability_contract(device)
    ids = {item.id for item in contract.capabilities}
    assert {"device.power", "light.brightness", "light.color"} <= ids
    assert contract.writable is False


def test_ambiguous_mac_only_device_gets_no_control_adapter():
    device = DeviceRecord(
        id="unknown-1",
        vendor="TP-Link Corporation Limited",
        ip_addresses={"192.168.99.104"},
        mac_addresses={"48:22:54:2e:62:5d"},
        category="unknown",
    )
    contract = build_capability_contract(device)
    assert contract.writable is False
    assert contract.adapters == []
    assert contract.capabilities == []


def test_kasa_smart_switch_contract_is_planned_not_writable():
    device = DeviceRecord(
        id="kasa-1",
        names={"Kasa Smart Switch"},
        category="smart_home",
        device_type="smart_switch",
        capabilities={"kasa.local"},
    )
    contract = build_capability_contract(device)
    assert contract.writable is False
    assert any(item.id == "kasa-local" for item in contract.adapters)
    power = next(item for item in contract.capabilities if item.id == "device.power")
    assert power.status.value == "planned"
    assert power.adapter_id == "kasa-local"


def test_kasa_dimmer_adds_planned_brightness_capability():
    device = DeviceRecord(
        id="kasa-dimmer-1",
        names={"Kasa Dimmer"},
        category="smart_home",
        device_type="smart_switch",
        capabilities={"kasa.local", "kasa.dimmer"},
    )
    contract = build_capability_contract(device)
    brightness = next(
        item for item in contract.capabilities if item.id == "light.brightness"
    )
    adapter = next(item for item in contract.adapters if item.id == "kasa-local")
    assert brightness.status == CapabilityStatus.PLANNED
    assert brightness.adapter_id == "kasa-local"
    assert {"brightness.get", "brightness.set"} <= set(adapter.operations)
    assert contract.writable is False


def test_lg_webos_media_contract_adds_read_only_native_adapter():
    device = DeviceRecord(
        id="lg-1", names={"LG webOS TV 0A40"}, vendor="LG Electronics",
        model="UT8000AUA", category="media",
        capabilities={"media.upnp_renderer", "media.dial"},
    )
    contract = build_capability_contract(device)
    assert contract.writable is False
    adapter = next(item for item in contract.adapters if item.id == "lg-webos-ssap")
    assert adapter.status == CapabilityStatus.PLANNED
    assert adapter.operations == ["state.read"]
    native = next(item for item in contract.capabilities if item.id == "media.native_state")
    assert native.adapter_id == "lg-webos-ssap"
    assert native.status == CapabilityStatus.PLANNED
