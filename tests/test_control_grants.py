import pytest

from iot_discovery.control_authorization import evaluate_control_authorization
from iot_discovery.control_grants import ControlGrantStore


def enable_policy(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "upnp-av")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "media.stop")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", "tv-1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "secret")
    decision = evaluate_control_authorization(
        "tv-1", "upnp-av", "media.stop", "Bearer secret"
    )
    assert decision.allowed is True
    return decision


def test_grant_is_single_use_and_intent_bound(monkeypatch):
    auth = enable_policy(monkeypatch)
    store = ControlGrantStore()
    grant = store.issue(
        "tv-1", "upnp-av", "media.stop", {}, authorization=auth
    )
    decision = store.consume(
        grant["grant"], "tv-1", "upnp-av", "media.stop", {}
    )
    assert decision.allowed is True
    assert store.active_count() == 0
    with pytest.raises(PermissionError, match="already used"):
        store.consume(grant["grant"], "tv-1", "upnp-av", "media.stop", {})


def test_parameter_mismatch_consumes_grant(monkeypatch):
    auth = enable_policy(monkeypatch)
    store = ControlGrantStore()
    grant = store.issue(
        "tv-1", "upnp-av", "media.stop", {"x": 1}, authorization=auth
    )
    with pytest.raises(PermissionError, match="does not match"):
        store.consume(
            grant["grant"], "tv-1", "upnp-av", "media.stop", {"x": 2}
        )
    with pytest.raises(PermissionError, match="already used"):
        store.consume(
            grant["grant"], "tv-1", "upnp-av", "media.stop", {"x": 1}
        )


def test_expired_grant_fails_closed(monkeypatch):
    auth = enable_policy(monkeypatch)
    store = ControlGrantStore()
    grant = store.issue(
        "tv-1", "upnp-av", "media.stop", {},
        authorization=auth, ttl_seconds=-1,
    )
    with pytest.raises(PermissionError, match="expired"):
        store.consume(grant["grant"], "tv-1", "upnp-av", "media.stop", {})


def test_policy_revocation_after_issue_fails_closed(monkeypatch):
    auth = enable_policy(monkeypatch)
    store = ControlGrantStore()
    grant = store.issue(
        "tv-1", "upnp-av", "media.stop", {}, authorization=auth
    )
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "0")
    with pytest.raises(PermissionError, match="no longer authorizes"):
        store.consume(grant["grant"], "tv-1", "upnp-av", "media.stop", {})


def test_raw_grant_token_is_not_stored(monkeypatch):
    auth = enable_policy(monkeypatch)
    store = ControlGrantStore()
    grant = store.issue(
        "tv-1", "upnp-av", "media.stop", {}, authorization=auth
    )
    assert grant["grant"] not in store._records
    assert store.active_count() == 1


def test_mismatched_authorization_cannot_mint_grant(monkeypatch):
    auth = enable_policy(monkeypatch)
    store = ControlGrantStore()
    with pytest.raises(PermissionError, match="does not match grant intent"):
        store.issue(
            "tv-2", "upnp-av", "media.stop", {}, authorization=auth
        )
