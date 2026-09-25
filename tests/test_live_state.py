import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from iot_discovery.live_state import (
    LiveStateStore,
    kasa_state_values,
    upnp_av_state_values,
)


def run(coro):
    return asyncio.run(coro)


def test_live_state_tracks_field_freshness():
    store = LiveStateStore()
    observed = datetime.now(timezone.utc) - timedelta(seconds=15)
    run(store.update(
        "device-1", "kasa-local",
        {"power.on": True, "light.brightness": 34},
        stale_after_seconds=30,
        observed_at=observed,
    ))
    snapshot = run(store.get("device-1"))
    assert snapshot.available is True
    assert snapshot.fresh_fields == 2
    assert snapshot.stale_fields == 0
    assert snapshot.fields["power.on"].fresh is True


def test_live_state_marks_expired_fields_stale():
    store = LiveStateStore()
    observed = datetime.now(timezone.utc) - timedelta(seconds=90)
    run(store.update(
        "device-1", "kasa-local", {"power.on": False},
        stale_after_seconds=30,
        observed_at=observed,
    ))
    snapshot = run(store.get("device-1"))
    assert snapshot.fresh_fields == 0
    assert snapshot.stale_fields == 1
    assert snapshot.fields["power.on"].fresh is False


def test_source_refresh_replaces_only_its_own_missing_fields():
    store = LiveStateStore()
    run(store.update(
        "device-1", "kasa-local",
        {"power.on": True, "light.brightness": 50},
        stale_after_seconds=300,
    ))
    run(store.update(
        "device-1", "upnp-av", {"media.volume": 7},
        stale_after_seconds=300,
    ))
    run(store.update(
        "device-1", "kasa-local", {"power.on": False},
        stale_after_seconds=300,
    ))
    snapshot = run(store.get("device-1"))
    assert snapshot.fields["power.on"].value is False
    assert "light.brightness" not in snapshot.fields
    assert snapshot.fields["media.volume"].value == 7


def test_kasa_and_upnp_normalizers_share_vendor_neutral_keys():
    kasa = SimpleNamespace(is_on=True, brightness=72)
    upnp = SimpleNamespace(
        volume=11,
        muted=False,
        transport_state="PLAYING",
        transport_status="OK",
        transport_speed="1",
    )
    assert kasa_state_values(kasa) == {
        "power.on": True,
        "light.brightness": 72,
    }
    assert upnp_av_state_values(upnp) == {
        "media.volume": 11,
        "media.muted": False,
        "media.transport_state": "PLAYING",
        "media.transport_status": "OK",
        "media.transport_speed": "1",
    }


def test_change_callback_only_fires_for_value_or_source_changes():
    store = LiveStateStore()
    events = []

    async def changed(snapshot, fields, source):
        events.append((snapshot.device_id, fields, source))

    store.set_change_callback(changed)
    run(store.update(
        "device-1", "kasa-local", {"power.on": True},
        stale_after_seconds=300,
    ))
    run(store.update(
        "device-1", "kasa-local", {"power.on": True},
        stale_after_seconds=300,
    ))
    run(store.update(
        "device-1", "kasa-local", {"power.on": False},
        stale_after_seconds=300,
    ))

    assert events == [
        ("device-1", ["power.on"], "kasa-local"),
        ("device-1", ["power.on"], "kasa-local"),
    ]
