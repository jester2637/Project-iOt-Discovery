from iot_discovery.control_authorization import evaluate_control_authorization


def clear_env(monkeypatch):
    for name in (
        "IOT_DISCOVERY_CONTROL_ENABLED",
        "IOT_DISCOVERY_CONTROL_ADAPTERS",
        "IOT_DISCOVERY_CONTROL_OPERATIONS",
        "IOT_DISCOVERY_CONTROL_DEVICES",
        "IOT_DISCOVERY_CONTROL_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)


def test_authorization_fails_closed_without_token_or_policy(monkeypatch):
    clear_env(monkeypatch)
    decision = evaluate_control_authorization(
        "tv-1", "upnp-av", "media.set_volume", None
    )
    assert decision.allowed is False
    assert decision.token_configured is False
    assert decision.policy_enabled is False


def test_authorization_requires_exact_token_and_scopes(monkeypatch):
    clear_env(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "upnp-av")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "media.set_volume")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", "tv-1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "secret-token")
    denied = evaluate_control_authorization(
        "tv-1", "upnp-av", "media.set_volume", "Bearer wrong"
    )
    assert denied.allowed is False
    assert denied.token_configured is True
    assert denied.token_valid is False

    allowed = evaluate_control_authorization(
        "tv-1", "upnp-av", "media.set_volume", "Bearer secret-token"
    )
    assert allowed.allowed is True
    assert allowed.token_valid is True
    assert allowed.device_allowed is True
    assert allowed.adapter_allowed is True
    assert allowed.operation_allowed is True

    wrong_device = evaluate_control_authorization(
        "tv-2", "upnp-av", "media.set_volume", "Bearer secret-token"
    )
    assert wrong_device.allowed is False
    assert wrong_device.device_allowed is False
