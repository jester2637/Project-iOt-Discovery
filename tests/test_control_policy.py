import pytest

from iot_discovery.control_policy import assert_write_allowed, current_control_policy


def clear_control_env(monkeypatch):
    for name in (
        "IOT_DISCOVERY_CONTROL_ENABLED",
        "IOT_DISCOVERY_CONTROL_ADAPTERS",
        "IOT_DISCOVERY_CONTROL_OPERATIONS",
        "IOT_DISCOVERY_CONTROL_DEVICES",
    ):
        monkeypatch.delenv(name, raising=False)


def test_control_is_disabled_by_default(monkeypatch):
    clear_control_env(monkeypatch)
    policy = current_control_policy()
    assert policy.enabled is False
    with pytest.raises(PermissionError, match="disabled by default"):
        assert_write_allowed("upnp-av", "media.set_volume", "tv-1")


def test_control_requires_explicit_three_part_scope(monkeypatch):
    clear_control_env(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "upnp-av")
    policy = current_control_policy()
    assert "operations" in policy.reason
    assert "devices" in policy.reason
    with pytest.raises(PermissionError, match="Operation is not explicitly enabled"):
        assert_write_allowed("upnp-av", "media.set_volume", "tv-1")


def test_explicit_scope_allows_only_exact_tuple(monkeypatch):
    clear_control_env(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "upnp-av")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "media.set_volume")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", "tv-1")
    assert_write_allowed("upnp-av", "media.set_volume", "tv-1")
    with pytest.raises(PermissionError, match="Device is not explicitly enabled"):
        assert_write_allowed("upnp-av", "media.set_volume", "tv-2")
    with pytest.raises(PermissionError, match="Operation is not explicitly enabled"):
        assert_write_allowed("upnp-av", "media.stop", "tv-1")
