import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("lg_webos_pair_script", ROOT / "scripts" / "lg_webos_pair.py")
pair = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pair)


def configure_paths(monkeypatch, tmp_path):
    cred = tmp_path / "credentials"
    drop = tmp_path / "dropin"
    monkeypatch.setattr(pair, "CRED_DIR", cred)
    monkeypatch.setattr(pair, "DROPIN_DIR", drop)
    monkeypatch.setattr(pair, "DROPIN_FILE", drop / "lg-webos-credentials.conf")
    monkeypatch.setattr(pair, "LEGACY_KEY_FILE", cred / "lg_webos_client_key")
    monkeypatch.setattr(pair, "LEGACY_PIN_FILE", cred / "lg_webos_cert_sha256")
    monkeypatch.setattr(pair.os, "chown", lambda *args, **kwargs: None)
    monkeypatch.setattr(pair, "_restart_service", lambda: None)
    return cred, drop


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def test_invalid_device_id_is_rejected():
    with pytest.raises(ValueError):
        pair._validated_device_id("../../escape")


def test_adopt_legacy_switches_dropin_to_per_device_mode(monkeypatch, tmp_path):
    cred, _ = configure_paths(monkeypatch, tmp_path)
    write(pair.LEGACY_KEY_FILE, "legacy-key")
    write(pair.LEGACY_PIN_FILE, "ab" * 32)

    pair._adopt_legacy("device-1", replace=False)

    assert pair._device_key_file("device-1").read_text() == "legacy-key"
    assert pair._device_pin_file("device-1").read_text() == "ab" * 32
    text = pair.DROPIN_FILE.read_text()
    assert "LoadCredential=lg_webos_client_key_device-1:" in text
    assert "LoadCredential=lg_webos_cert_sha256_device-1:" in text
    assert "LoadCredential=lg_webos_client_key:" not in text
    assert pair.LEGACY_KEY_FILE.exists()
    assert pair.LEGACY_PIN_FILE.exists()


def test_dropin_renders_multiple_devices_deterministically(monkeypatch, tmp_path):
    configure_paths(monkeypatch, tmp_path)
    for device_id in ("z-device", "a-device"):
        write(pair._device_key_file(device_id), f"key-{device_id}")
        write(pair._device_pin_file(device_id), "cd" * 32)
    text = pair._dropin_text()
    assert text.index("a-device") < text.index("z-device")
    assert text.count("LoadCredential=") == 4
    assert "lg_webos_client_key:" not in text


def test_incomplete_per_device_pair_fails_closed(monkeypatch, tmp_path):
    configure_paths(monkeypatch, tmp_path)
    write(pair._device_key_file("device-1"), "key")
    with pytest.raises(RuntimeError, match="Incomplete"):
        pair._dropin_text()


def test_remove_one_device_preserves_other_device(monkeypatch, tmp_path):
    configure_paths(monkeypatch, tmp_path)
    for device_id in ("device-1", "device-2"):
        write(pair._device_key_file(device_id), f"key-{device_id}")
        write(pair._device_pin_file(device_id), "ef" * 32)
    pair._write_dropin()

    pair._remove_device("device-1")

    assert not pair._device_key_file("device-1").exists()
    assert not pair._device_pin_file("device-1").exists()
    assert pair._device_key_file("device-2").exists()
    text = pair.DROPIN_FILE.read_text()
    assert "device-1" not in text
    assert "device-2" in text
