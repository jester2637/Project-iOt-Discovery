"""Regression for Phase 1: periodic Kasa refresh must use status.configured.

All providers are fake; no physical devices or network connections are accessed.
"""
from __future__ import annotations

import asyncio

from iot_discovery import app as module
from iot_discovery.kasa_runtime import KasaCredentialStatus
from iot_discovery.models import DeviceRecord


class FakeRegistry:
    async def list_devices(self):
        return [
            DeviceRecord(id="kasa-test-1", capabilities={"kasa.local", "power.switch"}),
            DeviceRecord(id="not-kasa", capabilities={"media.upnp_renderer"}),
        ]


class FakeEvents:
    def __init__(self):
        self.published = []

    async def publish(self, kind, payload):
        self.published.append((kind, payload))


def credentials(enabled):
    return KasaCredentialStatus(
        configured=enabled,
        username_configured=enabled,
        password_configured=enabled,
        source="systemd_credentials" if enabled else "none",
    )


def test_refresh_when_configured_reads_only_kasa_and_publishes(monkeypatch):
    events = FakeEvents()
    read_ids, published_ids = [], []

    async def read_state(device, provider_id, timeout):
        read_ids.append(device.id)
        assert provider_id == "kasa-local"
        assert timeout == 3.0
        return object()

    async def publish_state(device_id, provider_read):
        published_ids.append(device_id)

    monkeypatch.setattr(module, "registry", FakeRegistry())
    monkeypatch.setattr(module, "events", events)
    monkeypatch.setattr(module, "current_kasa_credential_status", lambda: credentials(True))
    monkeypatch.setattr(module, "read_state_provider", read_state)
    monkeypatch.setattr(module, "_publish_provider_read", publish_state)

    result = asyncio.run(module._refresh_kasa_live_state_internal("test"))
    assert result == {
        "configured": True, "eligible": 1,
        "attempted": 1, "updated": 1, "errors": {},
    }
    assert read_ids == ["kasa-test-1"]
    assert published_ids == ["kasa-test-1"]
    assert [event for event, _ in events.published] == [
        "state.refresh_started", "state.refresh_completed",
    ]


def test_refresh_without_credentials_exits_without_network_reads(monkeypatch):
    events = FakeEvents()

    async def forbidden(*args, **kwargs):
        raise AssertionError("No network/provider read allowed")

    monkeypatch.setattr(module, "registry", FakeRegistry())
    monkeypatch.setattr(module, "events", events)
    monkeypatch.setattr(module, "current_kasa_credential_status", lambda: credentials(False))
    monkeypatch.setattr(module, "read_state_provider", forbidden)
    result = asyncio.run(module._refresh_kasa_live_state_internal("test"))
    assert result == {
        "configured": False, "eligible": 1,
        "attempted": 0, "updated": 0, "errors": {},
    }
    assert events.published == []
