import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import generate_local_tls as tls  # noqa: E402


def test_san_entries_include_hostname_local_name_and_ip():
    entries = tls.san_entries("iOt-RPi5", ["192.168.99.129"])
    assert entries == [
        "DNS:iOt-RPi5",
        "DNS:iOt-RPi5.local",
        "IP:192.168.99.129",
    ]


def test_san_entries_do_not_duplicate_local_suffix():
    assert tls.san_entries("iot-rpi5.local", []) == ["DNS:iot-rpi5.local"]


def test_san_entries_reject_invalid_identity():
    with pytest.raises(ValueError, match="Hostname"):
        tls.san_entries("bad host", [])
    with pytest.raises(ValueError):
        tls.san_entries("iot-rpi5", ["not-an-ip"])


def test_generate_refuses_existing_tls_material(monkeypatch, tmp_path):
    monkeypatch.setattr(tls.shutil, "which", lambda name: "openssl")
    (tmp_path / "server.key").write_text("existing", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Refusing to overwrite"):
        tls.generate(tmp_path, "iot-rpi5", ["192.168.99.129"])


def test_generate_builds_expected_san_certificate(monkeypatch, tmp_path):
    monkeypatch.setattr(tls.shutil, "which", lambda name: "openssl")
    calls = []
    ext_text = []

    def fake_run(args):
        calls.append(args)
        if "-extfile" in args:
            ext_text.append(Path(args[args.index("-extfile") + 1]).read_text(encoding="utf-8"))
        for flag in ("-keyout", "-out"):
            if flag in args:
                output = Path(args[args.index(flag) + 1])
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text("generated", encoding="utf-8")

    monkeypatch.setattr(tls, "run_checked", fake_run)
    paths = tls.generate(tmp_path, "iOt-RPi5", ["192.168.99.129"])
    assert len(calls) == 3
    assert paths["ca_cert"].exists()
    assert paths["server_cert"].exists()
    assert "DNS:iOt-RPi5" in ext_text[0]
    assert "DNS:iOt-RPi5.local" in ext_text[0]
    assert "IP:192.168.99.129" in ext_text[0]


def test_tls_deployment_never_enables_control_or_operator_sessions():
    root = Path(__file__).resolve().parents[1]
    installer = (root / "scripts" / "install_local_tls.sh").read_text(encoding="utf-8")
    example = (root / "deploy" / "tls.conf.example").read_text(encoding="utf-8")
    service = (root / "deploy" / "iot-discovery.service").read_text(encoding="utf-8")
    assert "IOT_DISCOVERY_TLS_CERTFILE" in installer
    assert "IOT_DISCOVERY_TLS_KEYFILE" in installer
    assert "IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED" not in installer
    assert "IOT_DISCOVERY_CONTROL_ENABLED" not in installer
    assert 'chown root:root "$CA_KEY"' in installer
    assert 'chmod 0600 "$CA_KEY"' in installer
    assert "IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED" not in example
    assert "IOT_DISCOVERY_CONTROL_ENABLED" not in example
    assert "-m iot_discovery.server" in service
    assert "IOT_DISCOVERY_TLS_CERTFILE" not in service
