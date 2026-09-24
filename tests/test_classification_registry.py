import asyncio

from iot_discovery.models import DiscoverySource, Observation
from iot_discovery.registry import DeviceRegistry


def run(coro):
    return asyncio.run(coro)


def test_registry_applies_classification_after_ingest():
    registry = DeviceRegistry()
    result = run(registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        names={"Master TV"},
        ip_addresses={"192.168.1.50"},
        device_type="media_player",
        capabilities={"media.cast"},
    )))
    assert result.category == "media"
    assert result.category_confidence >= 0.95
    assert result.category_evidence


def test_category_counts_include_unknown_and_classified():
    registry = DeviceRegistry()
    run(registry.ingest(Observation(
        source=DiscoverySource.MDNS,
        names={"Living Room TV"},
        device_type="media_player",
    )))
    run(registry.ingest(Observation(
        source=DiscoverySource.NEIGHBOR,
        ip_addresses={"192.168.1.99"},
        mac_addresses={"AA:BB:CC:DD:EE:FF"},
    )))
    counts = run(registry.category_counts())
    assert counts["media"] == 1
    assert counts["unknown"] == 1
