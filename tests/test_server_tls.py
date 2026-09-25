import pytest

from iot_discovery.server import appliance_server_config, uvicorn_kwargs


def clear_server_env(monkeypatch):
    for name in (
        "IOT_DISCOVERY_HOST",
        "IOT_DISCOVERY_PORT",
        "IOT_DISCOVERY_TLS_CERTFILE",
        "IOT_DISCOVERY_TLS_KEYFILE",
        "IOT_DISCOVERY_FORWARDED_ALLOW_IPS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_server_defaults_to_http_8080(monkeypatch):
    clear_server_env(monkeypatch)
    config = appliance_server_config()
    assert config.host == "0.0.0.0"
    assert config.port == 8080
    assert config.tls_enabled is False
    kwargs = uvicorn_kwargs(config)
    assert "ssl_certfile" not in kwargs
    assert "ssl_keyfile" not in kwargs


def test_server_rejects_partial_tls_configuration(monkeypatch, tmp_path):
    clear_server_env(monkeypatch)
    cert = tmp_path / "server.crt"
    cert.write_text("test", encoding="utf-8")
    monkeypatch.setenv("IOT_DISCOVERY_TLS_CERTFILE", str(cert))
    with pytest.raises(RuntimeError, match="requires both"):
        appliance_server_config()


def test_server_rejects_missing_tls_files(monkeypatch, tmp_path):
    clear_server_env(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_TLS_CERTFILE", str(tmp_path / "missing.crt"))
    monkeypatch.setenv("IOT_DISCOVERY_TLS_KEYFILE", str(tmp_path / "missing.key"))
    with pytest.raises(RuntimeError, match="does not exist"):
        appliance_server_config()


def test_server_enables_tls_only_with_readable_pair(monkeypatch, tmp_path):
    clear_server_env(monkeypatch)
    cert = tmp_path / "server.crt"
    key = tmp_path / "server.key"
    cert.write_text("cert", encoding="utf-8")
    key.write_text("key", encoding="utf-8")
    monkeypatch.setenv("IOT_DISCOVERY_TLS_CERTFILE", str(cert))
    monkeypatch.setenv("IOT_DISCOVERY_TLS_KEYFILE", str(key))
    config = appliance_server_config()
    assert config.tls_enabled is True
    kwargs = uvicorn_kwargs(config)
    assert kwargs["ssl_certfile"] == str(cert)
    assert kwargs["ssl_keyfile"] == str(key)
    assert kwargs["forwarded_allow_ips"] == "127.0.0.1"


def test_server_rejects_invalid_port(monkeypatch):
    clear_server_env(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_PORT", "70000")
    with pytest.raises(RuntimeError, match="between 1 and 65535"):
        appliance_server_config()
