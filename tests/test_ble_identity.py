import asyncio

from iot_discovery.discovery.ble import _random_identity_key
from iot_discovery.models import DiscoverySource, Observation
from iot_discovery.registry import DeviceRegistry


def test_anonymous_random_ble_has_no_stable_identity():
    assert _random_identity_key(set(), ["76"], []) is None
    assert _random_identity_key({"0102000000"}, ["76"], []) is None


def test_named_random_ble_fingerprint_is_deterministic():
    first = _random_identity_key({"Govee_H617C_5505"}, ["34818"], [])
    second = _random_identity_key({"Govee_H617C_5505"}, ["34818"], [])
    assert first is not None
    assert first == second
    assert first.startswith("ble-fingerprint:")


def test_rotating_ble_address_does_not_create_second_device():
    async def scenario():
        registry = DeviceRegistry()
        common = {"source": DiscoverySource.BLE, "names": {"Named sensor"}, "service_ids": {"ble-fingerprint:abc"}}
        await registry.ingest(Observation(**common, ble_addresses={"70:00:00:00:00:01"}, metadata={"address_type": "random"}))
        await registry.ingest(Observation(**common, ble_addresses={"70:00:00:00:00:02"}, metadata={"address_type": "random"}))
        return await registry.list_devices()

    devices = asyncio.run(scenario())
    assert len(devices) == 1
    assert devices[0].ble_addresses == {"70:00:00:00:00:02"}
