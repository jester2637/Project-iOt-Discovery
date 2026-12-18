import asyncio

from iot_discovery.discovery import kasa
from iot_discovery.models import DiscoverySource


class FakeProtocol:
    async def close(self):
        return None


class FakeConfig:
    def to_dict(self):
        return {
            "connection_type": {
                "device_family": "IOT.SMARTPLUGSWITCH",
                "encryption_type": "KLAP",
                "http_port": 80,
                "https": False,
                "login_version": 2,
            }
        }


class FakeDevice:
    model = "HS220"
    mac = "48:22:54:AA:BB:CC"
    alias = None
    config = FakeConfig()
    protocol = FakeProtocol()


def test_kasa_scan_normalizes_local_switch(monkeypatch):
    async def fake_discover(**kwargs):
        return {"192.168.1.44": FakeDevice()}

    monkeypatch.setattr(kasa.Discover, "discover", fake_discover)
    observations = asyncio.run(kasa.scan(1.0))
    assert len(observations) == 1
    item = observations[0]
    assert item.source == DiscoverySource.KASA
    assert item.ip_addresses == {"192.168.1.44"}
    assert item.mac_addresses == {"48:22:54:aa:bb:cc"}
    assert item.model == "HS220"
    assert item.device_type == "smart_switch"
    assert "kasa.local" in item.capabilities
    assert "kasa.dimmer" in item.capabilities
    assert item.metadata["connection_type"]["encryption_type"] == "KLAP"


def test_parse_failure_closes_all_discovered_protocols(monkeypatch):
    import pytest
    closed = []

    class Protocol:
        def __init__(self, name):
            self.name = name

        async def close(self):
            closed.append(self.name)
            if self.name == 'broken':
                raise OSError('close failed')

    class BrokenDevice(FakeDevice):
        protocol = Protocol('broken')

        @property
        def model(self):
            raise ValueError('invalid discovery metadata')

    healthy = FakeDevice()
    healthy.protocol = Protocol('healthy')

    async def discover(**kwargs):
        return {'192.0.2.1': BrokenDevice(), '192.0.2.2': healthy}

    monkeypatch.setattr(kasa.Discover, 'discover', discover)
    with pytest.raises(ValueError, match='invalid discovery metadata'):
        asyncio.run(kasa.scan())
    assert closed == ['broken', 'healthy']
