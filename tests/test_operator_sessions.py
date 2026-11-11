import inspect
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iot_discovery.app import app
from iot_discovery.operator_sessions import (
    COOKIE_NAME,
    OperatorSessionError,
    OperatorSessionManager,
    current_operator_session_policy,
    token_digest,
    operator_session_store_path,
)


def write_ticket(path, token, expires_at):
    path.write_text(json.dumps({
        "version": 1,
        "token_digest": token_digest(token),
        "created_at": expires_at - 60,
        "expires_at": expires_at,
    }), encoding="utf-8")


def test_operator_sessions_default_disabled(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", raising=False)
    assert current_operator_session_policy().enabled is False


def test_manager_rejects_when_disabled(monkeypatch, tmp_path):
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", raising=False)
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(tmp_path / "pair.json"))
    with pytest.raises(OperatorSessionError, match="disabled"):
        OperatorSessionManager().consume_pairing_token(
            "123456", scheme="https", client_host="192.168.1.10", user_agent="test"
        )


def test_manager_rejects_plain_http_lan_without_consuming_ticket(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    path = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(path))
    token = "482731"
    write_ticket(path, token, time.time() + 120)
    with pytest.raises(OperatorSessionError, match="requires HTTPS"):
        OperatorSessionManager().consume_pairing_token(
            token, scheme="http", client_host="192.168.1.10", user_agent="test"
        )
    assert path.exists()


def test_pairing_is_single_use_and_session_is_client_and_csrf_bound(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    path = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(path))
    token = "482731"
    now = [1000.0]
    write_ticket(path, token, now[0] + 120)
    manager = OperatorSessionManager(clock=lambda: now[0])
    issued = manager.consume_pairing_token(
        token, scheme="https", client_host="192.168.1.10", user_agent="browser-a"
    )
    assert not path.exists()
    assert token not in issued.cookie_value
    assert manager.verify(
        issued.cookie_value, scheme="https", client_host="192.168.1.10", user_agent="browser-a"
    ).authenticated is True
    assert manager.verify(
        issued.cookie_value, scheme="https", client_host="192.168.1.11", user_agent="browser-a"
    ).authenticated is False
    assert manager.verify(
        issued.cookie_value, scheme="https", client_host="192.168.1.10", user_agent="browser-b"
    ).authenticated is False
    assert manager.verify(
        issued.cookie_value, scheme="https", client_host="192.168.1.10", user_agent="browser-a",
        csrf_token="wrong", require_csrf=True,
    ).authenticated is False
    assert manager.verify(
        issued.cookie_value, scheme="https", client_host="192.168.1.10", user_agent="browser-a",
        csrf_token=issued.csrf_token, require_csrf=True,
    ).authenticated is True
    with pytest.raises(OperatorSessionError, match="pairing failed"):
        manager.consume_pairing_token(
            token, scheme="https", client_host="192.168.1.10", user_agent="browser-a"
        )


def test_pairing_rejects_malformed_pin(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    path = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(path))
    write_ticket(path, "482731", time.time() + 120)
    manager = OperatorSessionManager()
    for candidate in ("48273", "4827319", "48A731", "abcdef"):
        with pytest.raises(OperatorSessionError, match="Operator pairing failed"):
            manager.consume_pairing_token(
                candidate, scheme="https", client_host="192.168.1.10", user_agent="test"
            )
    assert path.exists()


def test_pairing_accepts_grouped_six_digit_pin(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    path = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(path))
    write_ticket(path, "482731", time.time() + 120)
    issued = OperatorSessionManager().consume_pairing_token(
        "482 731", scheme="https", client_host="192.168.1.10", user_agent="test"
    )
    assert issued.cookie_value
    assert not path.exists()


def test_operator_session_expires(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSION_TTL", "60")
    path = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(path))
    token = "482731"
    now = [1000.0]
    write_ticket(path, token, now[0] + 120)
    manager = OperatorSessionManager(clock=lambda: now[0])
    issued = manager.consume_pairing_token(
        token, scheme="https", client_host="192.168.1.10", user_agent="browser-a"
    )
    now[0] += 61
    status = manager.verify(
        issued.cookie_value, scheme="https", client_host="192.168.1.10", user_agent="browser-a"
    )
    assert status.authenticated is False
    assert "expired" in status.reason


def test_operator_pair_route_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", raising=False)
    with TestClient(app, base_url="https://iot.test") as client:
        response = client.post("/operator/pair", json={"token": "123456"})
    assert response.status_code == 503


def test_operator_pair_route_uses_secure_http_only_cookie_and_csrf(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    path = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(path))
    token = "482731"
    write_ticket(path, token, time.time() + 120)
    with TestClient(app, base_url="https://iot.test") as client:
        paired = client.post("/operator/pair", json={"token": token})
        assert paired.status_code == 200
        assert paired.headers["cache-control"] == "no-store"
        body = paired.json()
        assert body["authenticated"] is True
        assert body["csrf_header"] == "X-IOT-Operator-CSRF"
        cookie = paired.headers["set-cookie"]
        assert "HttpOnly" in cookie
        assert "SameSite=strict" in cookie
        assert "Secure" in cookie
        assert token not in cookie
        status = client.get("/operator/session")
        assert status.headers["cache-control"] == "no-store"
        assert status.json()["authenticated"] is True
        bad_logout = client.post("/operator/logout", headers={"X-IOT-Operator-CSRF": "wrong"})
        assert bad_logout.status_code == 403
        logout = client.post(
            "/operator/logout", headers={"X-IOT-Operator-CSRF": body["csrf_token"]}
        )
        assert logout.status_code == 200
        assert logout.headers["cache-control"] == "no-store"
        assert logout.json()["authenticated"] is False
        assert client.get("/operator/session").json()["authenticated"] is False


def test_authenticated_session_status_recovers_csrf(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    path = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(path))
    token = "482731"
    write_ticket(path, token, time.time() + 120)
    with TestClient(app, base_url="https://iot.test") as client:
        paired = client.post("/operator/pair", json={"token": token})
        assert paired.status_code == 200
        issued_csrf = paired.json()["csrf_token"]
        status = client.get("/operator/session")
        assert status.status_code == 200
        assert status.headers["cache-control"] == "no-store"
        body = status.json()
        assert body["authenticated"] is True
        assert body["csrf_token"] == issued_csrf
        assert body["csrf_header"] == "X-IOT-Operator-CSRF"


def test_plain_http_lan_pairing_route_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    path = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(path))
    token = "482731"
    write_ticket(path, token, time.time() + 120)
    with TestClient(app, base_url="http://192.168.99.129") as client:
        response = client.post("/operator/pair", json={"token": token})
    assert response.status_code == 403
    assert path.exists()


def test_security_policy_advertises_operator_boundary(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", raising=False)
    with TestClient(app) as client:
        payload = client.get("/security-policy").json()
    assert payload["operator_sessions_enabled"] is False
    assert payload["operator_pairing_requires_secure_transport"] is True
    assert 60 <= payload["operator_session_ttl_seconds"] <= 3600
    assert 30 <= payload["operator_pairing_ttl_seconds"] <= 600
    assert payload["dashboard_mutating_control_exposed"] is False


def test_operator_routes_do_not_expose_control_grant_or_execution():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
    for path in ("/operator/pair", "/operator/session", "/operator/logout"):
        assert path in schema["paths"]
    pair_schema = json.dumps(schema["paths"]["/operator/pair"])
    assert "control-grant" not in pair_schema
    assert "X-Control-Grant" not in pair_schema
    assert "IOT_DISCOVERY_CONTROL_TOKEN" not in pair_schema

def test_operator_ui_requires_exact_six_digit_pin():
    script = (Path(__file__).resolve().parents[1] / "src" / "iot_discovery" / "static" / "operator.js").read_text(encoding="utf-8")
    assert "/^[0-9]{6}$/.test(token)" in script
    assert "token.length < 20" not in script


def test_pairing_helper_writes_only_digest(monkeypatch, tmp_path):
    pairing_file = tmp_path / "pair.json"
    env = os.environ.copy()
    env["IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED"] = "1"
    env["IOT_DISCOVERY_OPERATOR_PAIRING_FILE"] = str(pairing_file)
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parents[1] / "scripts" / "operator_pair.py")],
        env=env, capture_output=True, text=True, check=True,
    )
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    token = lines[1]
    assert len(token) == 6
    assert token.isascii() and token.isdigit()
    stored = pairing_file.read_text(encoding="utf-8")
    payload = json.loads(stored)
    assert token not in stored
    assert payload["token_digest"] == token_digest(token)
    assert payload["expires_at"] > payload["created_at"]

def test_malformed_pairing_ticket_fails_generically(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    path = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(path))
    token = "482731"
    path.write_text(json.dumps({
        "token_digest": token_digest(token), "expires_at": "not-a-timestamp"
    }), encoding="utf-8")
    with pytest.raises(OperatorSessionError, match="Operator pairing failed"):
        OperatorSessionManager().consume_pairing_token(
            token, scheme="https", client_host="192.168.1.10", user_agent="test"
        )


def test_operator_sessions_are_not_accepted_by_physical_control_handlers():
    from iot_discovery import app as app_module

    grant_source = inspect.getsource(app_module.issue_control_grant)
    execute_source = inspect.getsource(app_module.execute_command)
    assert "operator_sessions" not in grant_source
    assert "operator_sessions" not in execute_source
    assert "evaluate_control_authorization" in grant_source
    assert "control_grants.consume" in execute_source


def test_local_panel_session_persists_across_manager_restart(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_TTL", "7200")
    store = tmp_path / "sessions.json"
    pair = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSION_STORE", str(store))
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(pair))
    now = [1000.0]
    token = "482731"
    write_ticket(pair, token, now[0] + 120)

    first = OperatorSessionManager(clock=lambda: now[0])
    issued = first.consume_pairing_token(
        token, scheme="https", client_host="127.0.0.1", user_agent="kiosk-browser"
    )
    assert issued.ttl_seconds == 7200
    assert store.exists()
    assert (store.stat().st_mode & 0o777) == 0o600
    raw = store.read_text(encoding="utf-8")
    assert issued.cookie_value not in raw
    assert token not in raw

    second = OperatorSessionManager(clock=lambda: now[0])
    assert second.restore_persistent() == 1
    assert second.verify(
        issued.cookie_value, scheme="https", client_host="127.0.0.1",
        user_agent="kiosk-browser", csrf_token=issued.csrf_token, require_csrf=True,
    ).authenticated is True
    assert second.verify(
        issued.cookie_value, scheme="https", client_host="192.168.1.20",
        user_agent="kiosk-browser",
    ).authenticated is False


def test_remote_operator_session_remains_memory_only_when_panel_persistence_enabled(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST", "1")
    store = tmp_path / "sessions.json"
    pair = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSION_STORE", str(store))
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(pair))
    token = "482731"
    write_ticket(pair, token, time.time() + 120)
    manager = OperatorSessionManager()
    issued = manager.consume_pairing_token(
        token, scheme="https", client_host="192.168.1.20", user_agent="remote-browser"
    )
    assert issued.ttl_seconds == current_operator_session_policy().ttl_seconds
    assert not store.exists()
    restarted = OperatorSessionManager()
    assert restarted.restore_persistent() == 0
    assert restarted.verify(
        issued.cookie_value, scheme="https", client_host="192.168.1.20",
        user_agent="remote-browser",
    ).authenticated is False


def test_persistent_local_panel_logout_removes_server_record(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST", "1")
    store = tmp_path / "sessions.json"
    pair = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSION_STORE", str(store))
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(pair))
    token = "482731"
    write_ticket(pair, token, time.time() + 120)
    manager = OperatorSessionManager()
    issued = manager.consume_pairing_token(
        token, scheme="https", client_host="127.0.0.1", user_agent="kiosk"
    )
    assert store.exists()
    manager.revoke(issued.cookie_value)
    assert not store.exists()


def test_expired_persistent_panel_session_is_not_restored(monkeypatch, tmp_path):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST", "1")
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_TTL", "3600")
    store = tmp_path / "sessions.json"
    pair = tmp_path / "pair.json"
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSION_STORE", str(store))
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(pair))
    now = [1000.0]
    token = "482731"
    write_ticket(pair, token, 1120)
    manager = OperatorSessionManager(clock=lambda: now[0])
    manager.consume_pairing_token(
        token, scheme="https", client_host="127.0.0.1", user_agent="kiosk"
    )
    now[0] += 3601
    restarted = OperatorSessionManager(clock=lambda: now[0])
    assert restarted.restore_persistent() == 0
    assert not store.exists()


def test_operator_policy_exposes_local_panel_persistence_defaults(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST", raising=False)
    policy = current_operator_session_policy()
    assert policy.local_panel_persistence_enabled is False
    assert 3600 <= policy.local_panel_ttl_seconds <= 7776000
