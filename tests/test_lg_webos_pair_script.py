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
    monkeypatch.setattr(pair.os, "chown", lambda *args, **kwargs: None, raising=False)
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


@pytest.mark.parametrize("legacy", ["both", "key", "pin"])
def test_last_device_removal_cannot_reactivate_legacy(monkeypatch, tmp_path, legacy):
    configure_paths(monkeypatch, tmp_path)
    write(pair._device_key_file("device-1"), "device-key")
    write(pair._device_pin_file("device-1"), "ab" * 32)
    if legacy in ("both", "key"):
        write(pair.LEGACY_KEY_FILE, "legacy-key")
    if legacy in ("both", "pin"):
        write(pair.LEGACY_PIN_FILE, "cd" * 32)
    pair._write_dropin()
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    restarts = []
    monkeypatch.setattr(pair, "_restart_service", lambda: restarts.append(True))

    with pytest.raises(SystemExit, match="--remove"):
        pair._remove_device("device-1")

    assert restarts == []
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def test_last_device_without_legacy_can_be_removed(monkeypatch, tmp_path):
    configure_paths(monkeypatch, tmp_path)
    write(pair._device_key_file("device-1"), "key")
    write(pair._device_pin_file("device-1"), "ab" * 32)
    pair._write_dropin()
    restarts = []
    monkeypatch.setattr(pair, "_restart_service", lambda: restarts.append(True))
    pair._remove_device("device-1")
    assert not pair.DROPIN_FILE.exists()
    assert not pair._device_key_file("device-1").exists()
    assert not pair._device_pin_file("device-1").exists()
    assert restarts == [True]


def test_remove_all_clears_retained_legacy_and_per_device_credentials(monkeypatch, tmp_path):
    configure_paths(monkeypatch, tmp_path)
    write(pair.LEGACY_KEY_FILE, "legacy")
    write(pair.LEGACY_PIN_FILE, "ab" * 32)
    write(pair._device_key_file("device-1"), "device")
    write(pair._device_pin_file("device-1"), "cd" * 32)
    pair._write_dropin()
    pair._remove_all()
    assert not pair.DROPIN_FILE.exists()
    assert list(pair.CRED_DIR.iterdir()) == []


def test_incomplete_other_device_blocks_removal_before_mutation(monkeypatch, tmp_path):
    configure_paths(monkeypatch, tmp_path)
    write(pair._device_key_file("device-1"), "key")
    write(pair._device_pin_file("device-1"), "ab" * 32)
    pair._write_dropin()
    write(pair._device_key_file("device-2"), "partial-key")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    with pytest.raises(RuntimeError, match="Incomplete"):
        pair._remove_device("device-1")
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def test_unknown_device_removal_preserves_credentials(monkeypatch, tmp_path):
    configure_paths(monkeypatch, tmp_path)
    write(pair._device_key_file("device-1"), "key")
    write(pair._device_pin_file("device-1"), "ab" * 32)
    pair._write_dropin()
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    with pytest.raises(SystemExit, match="No LG per-device"):
        pair._remove_device("unknown")
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
