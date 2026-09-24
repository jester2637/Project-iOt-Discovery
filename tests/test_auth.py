from iot_discovery.auth import authorize


def test_admin_auth_disabled_without_token(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_ADMIN_TOKEN", raising=False)
    decision = authorize("admin", None)
    assert decision.configured is False
    assert decision.allowed is False


def test_admin_auth_accepts_matching_bearer(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_ADMIN_TOKEN", "secret-value")
    decision = authorize("admin", "Bearer secret-value")
    assert decision.configured is True
    assert decision.allowed is True


def test_admin_auth_rejects_wrong_bearer(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_ADMIN_TOKEN", "secret-value")
    decision = authorize("admin", "Bearer wrong")
    assert decision.allowed is False
