import asyncio

import pytest

from iot_discovery import discovery_registry
from iot_discovery.discovery import mdns, neighbors
from iot_discovery.discovery_registry import (
    DiscoverySourceNotImplemented,
    discovery_source_catalog,
    discovery_source_names,
    run_discovery_source,
)
from iot_discovery.models import DiscoverySource, Observation


def test_discovery_catalog_is_complete_and_non_mutating():
    assert discovery_source_names() == ("ble", "kasa", "mdns", "neighbor", "ssdp")
    catalog = discovery_source_catalog()
    assert {item["source_id"] for item in catalog} == set(discovery_source_names())
    assert all(item["mutating"] is False for item in catalog)


def test_discovery_registry_is_immutable():
    with pytest.raises(TypeError):
        discovery_registry._DISCOVERY_SOURCES["new-source"] = (
            discovery_registry._DISCOVERY_SOURCES["mdns"]
        )


def test_unknown_discovery_source_fails_closed():
    with pytest.raises(DiscoverySourceNotImplemented, match="unknown"):
        asyncio.run(run_discovery_source("unknown", 3.0))


def test_timeout_aware_source_receives_timeout(monkeypatch):
    async def fake_scan(timeout):
        assert timeout == 4.0
        return [Observation(source=DiscoverySource.MDNS)]

    monkeypatch.setattr(mdns, "scan", fake_scan)
    result = asyncio.run(run_discovery_source("mdns", 4.0))
    assert len(result) == 1
    assert result[0].source == DiscoverySource.MDNS


def test_neighbor_source_preserves_no_timeout_signature(monkeypatch):
    async def fake_scan():
        return [Observation(source=DiscoverySource.NEIGHBOR)]

    monkeypatch.setattr(neighbors, "scan", fake_scan)
    result = asyncio.run(run_discovery_source("neighbor", 9.0))
    assert len(result) == 1
    assert result[0].source == DiscoverySource.NEIGHBOR


def test_mutating_discovery_source_fails_closed(monkeypatch):
    blocked = discovery_registry.DiscoverySourceSpec(
        "blocked", "iot_discovery.discovery.mdns", mutating=True
    )
    monkeypatch.setattr(
        discovery_registry, "_DISCOVERY_SOURCES", {"blocked": blocked}
    )
    with pytest.raises(PermissionError, match="marked mutating"):
        asyncio.run(run_discovery_source("blocked", 3.0))
