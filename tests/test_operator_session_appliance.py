import os
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import operator_pair  # noqa: E402


def test_pairing_helper_reads_managed_dropin_when_shell_is_unset(monkeypatch, tmp_path):
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", raising=False)
    monkeypatch.delenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", raising=False)
    service_pairing = tmp_path / "service-pair.json"
    dropin = tmp_path / "operator-sessions.conf"
    dropin.write_text("\n".join([
        operator_pair.MANAGED_MARKER,
        "[Service]",
        "Environment=IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED=1",
        "Environment=IOT_DISCOVERY_OPERATOR_SESSION_TTL=600",
        "Environment=IOT_DISCOVERY_OPERATOR_PAIRING_TTL=90",
        "Environment=IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST=1",
        "Environment=IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_TTL=7200",
        f"Environment=IOT_DISCOVERY_OPERATOR_SESSION_STORE={tmp_path / 'sessions.json'}",
        f"Environment=IOT_DISCOVERY_OPERATOR_PAIRING_FILE={service_pairing}",
    ]), encoding="utf-8")
    monkeypatch.setattr(operator_pair, "MANAGED_OPERATOR_DROPIN", dropin)
    policy, path, source = operator_pair.effective_pairing_context()
    assert policy.enabled is True
    assert policy.ttl_seconds == 600
    assert policy.pairing_ttl_seconds == 90
    assert policy.local_panel_persistence_enabled is True
    assert policy.local_panel_ttl_seconds == 7200
    assert path == service_pairing
    assert source == "managed systemd drop-in"


def test_pairing_helper_honors_explicit_shell_disable(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "0")
    monkeypatch.setattr(
        operator_pair, "_managed_operator_environment",
        lambda: (_ for _ in ()).throw(AssertionError("systemd fallback must not run")),
    )
    policy, _path, source = operator_pair.effective_pairing_context()
    assert policy.enabled is False
    assert source == "process environment"


def test_managed_dropin_parser_rejects_unmanaged_or_non_operator_settings(tmp_path):
    unmanaged = tmp_path / "unmanaged.conf"
    unmanaged.write_text(
        "[Service]\nEnvironment=IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED=1\n",
        encoding="utf-8",
    )
    assert operator_pair._managed_operator_environment(unmanaged) == {}

    managed = tmp_path / "managed.conf"
    managed.write_text("\n".join([
        operator_pair.MANAGED_MARKER,
        "[Service]",
        "Environment=IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED=1",
        "Environment=IOT_DISCOVERY_OPERATOR_PAIRING_TTL=120",
        "Environment=IOT_DISCOVERY_CONTROL_TOKEN=must-not-be-read",
    ]), encoding="utf-8")
    assert operator_pair._managed_operator_environment(managed) == {
        "IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED": "1",
        "IOT_DISCOVERY_OPERATOR_PAIRING_TTL": "120",
    }


def test_operator_session_installer_requires_tls_and_never_enables_control():
    root = Path(__file__).resolve().parents[1]
    installer = (root / "scripts" / "install_operator_sessions.sh").read_text(encoding="utf-8")
    example = (root / "deploy" / "operator-sessions.conf.example").read_text(encoding="utf-8")
    assert "tls_configured" in installer
    assert "IOT_DISCOVERY_TLS_CERTFILE" in installer
    assert "IOT_DISCOVERY_TLS_KEYFILE" in installer
    assert "IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED=1" in installer
    assert "IOT_DISCOVERY_OPERATOR_SESSION_TTL=900" in installer
    assert "IOT_DISCOVERY_OPERATOR_PAIRING_TTL=120" in installer
    assert "IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST=1" in installer
    assert "IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_TTL=2592000" in installer
    assert "IOT_DISCOVERY_OPERATOR_SESSION_STORE=" in installer
    assert "Refusing to modify unmanaged drop-in" in installer
    assert "rolling back operator-session configuration" in installer
    assert "IOT_DISCOVERY_CONTROL_ENABLED" not in installer
    assert "IOT_DISCOVERY_KASA_WRITE_ENABLED" not in installer
    assert "IOT_DISCOVERY_CONTROL_TOKEN" not in installer
    assert "IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED=1" in example
    assert "IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST=1" in example
    assert "IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_TTL=2592000" in example
    assert "IOT_DISCOVERY_OPERATOR_SESSION_STORE=" in example
    assert "IOT_DISCOVERY_CONTROL_" not in example
