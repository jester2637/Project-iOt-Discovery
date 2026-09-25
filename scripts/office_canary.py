#!/usr/bin/env python3
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
from urllib import error, request

SERVICE = "iot-discovery.service"
BASE_URL = "http://127.0.0.1:8080"
DEVICE_ID = "0fc588a5-2fa1-4525-be67-d87fee017530"
EXPECTED_IP = "192.168.99.107"
EXPECTED_MAC = "48:22:54:2e:65:95"
EXPECTED_MODEL = "HS200"
ADAPTER = "kasa-local"
OPERATION = "power.set"
TARGET = {"on": False}
CRED_DIR = Path("/etc/iot-discovery/credentials")
TOKEN_FILE = CRED_DIR / "office_canary_control_token"
DROPIN_DIR = Path(f"/etc/systemd/system/{SERVICE}.d")
DROPIN_FILE = DROPIN_DIR / "office-canary.conf"
MARKER = "# Project iOt Discovery Office canary - managed file"


def _api(path: str, *, method: str = "GET", payload: dict | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    req = request.Request(
        BASE_URL + path, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    with request.urlopen(req, timeout=8) as response:
        return json.loads(response.read().decode())


def _run(*args: str) -> None:
    subprocess.run(args, check=True)


def _require_root() -> None:
    if os.geteuid() != 0:
        raise SystemExit("Run with sudo: sudo python3 scripts/office_canary.py enable")


def _device() -> dict:
    devices = _api("/devices")
    match = next((item for item in devices if item.get("id") == DEVICE_ID), None)
    if match is None:
        raise RuntimeError("Office canary device ID is not present in the registry.")
    return match


def _validate_identity(device: dict) -> None:
    ips = set(device.get("ip_addresses") or [])
    macs = {str(value).lower() for value in device.get("mac_addresses") or []}
    caps = set(device.get("capabilities") or [])
    if EXPECTED_IP not in ips:
        raise RuntimeError(f"Office IP mismatch; expected {EXPECTED_IP}.")
    if EXPECTED_MAC.lower() not in macs:
        raise RuntimeError(f"Office MAC mismatch; expected {EXPECTED_MAC}.")
    if device.get("model") != EXPECTED_MODEL:
        raise RuntimeError(f"Office model mismatch; expected {EXPECTED_MODEL}.")
    if not {"kasa.local", "power.switch"}.issubset(caps):
        raise RuntimeError("Office no longer has the required Kasa power capabilities.")


def _readiness() -> dict:
    return _api(
        f"/devices/{DEVICE_ID}/control-readiness",
        method="POST",
        payload={
            "operation": OPERATION,
            "parameters": TARGET,
            "expected_ip": EXPECTED_IP,
            "expected_mac": EXPECTED_MAC,
        },
    )


def _validate_post_activation(readiness: dict, policy: dict) -> None:
    if not readiness.get("activation_ready") or readiness.get("blockers"):
        raise RuntimeError("Post-activation readiness did not become clean.")
    if set(policy.get("allowed_devices") or []) != {DEVICE_ID}:
        raise RuntimeError("Effective device scope is not Office-only.")
    if set(policy.get("allowed_adapters") or []) != {ADAPTER}:
        raise RuntimeError("Effective adapter scope is not Kasa-only.")
    if set(policy.get("allowed_operations") or []) != {OPERATION}:
        raise RuntimeError("Effective operation scope is not power.set-only.")


def _validate_pre_activation(readiness: dict) -> None:
    checks = {
        "identity_ready": True,
        "expected_ip_matches": True,
        "expected_mac_matches": True,
        "state_fresh": True,
        "current_value": True,
        "desired_value": False,
        "change_needed": True,
        "executor_implemented": True,
    }
    failed = [key for key, expected in checks.items() if readiness.get(key) != expected]
    if failed:
        raise RuntimeError("Office pre-activation validation failed: " + ", ".join(failed))


def _dropin_text() -> str:
    return "\n".join([
        MARKER,
        "[Service]",
        f"LoadCredential=control_token:{TOKEN_FILE}",
        "Environment=IOT_DISCOVERY_CONTROL_ENABLED=1",
        "Environment=IOT_DISCOVERY_KASA_WRITE_ENABLED=1",
        f"Environment=IOT_DISCOVERY_CONTROL_ADAPTERS={ADAPTER}",
        f"Environment=IOT_DISCOVERY_CONTROL_OPERATIONS={OPERATION}",
        f"Environment=IOT_DISCOVERY_CONTROL_DEVICES={DEVICE_ID}",
        "",
    ])


def _atomic_write(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, path)
        os.chmod(path, mode)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        Path(temporary).unlink(missing_ok=True)
        raise


def _managed_dropin_present() -> bool:
    try:
        return DROPIN_FILE.read_text(encoding="utf-8").startswith(MARKER)
    except OSError:
        return False


def _wait_for_api(timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            _api("/health")
            return
        except (error.URLError, ConnectionError, TimeoutError, OSError) as exc:
            last_error = exc
            time.sleep(0.25)
    raise RuntimeError("iot-discovery became active but its HTTP API did not become ready.") from last_error


def _restart() -> None:
    _run("systemctl", "daemon-reload")
    _run("systemctl", "restart", SERVICE)
    _run("systemctl", "is-active", "--quiet", SERVICE)
    _wait_for_api()


def disable(*, quiet: bool = False) -> None:
    _require_root()
    if DROPIN_FILE.exists() and not _managed_dropin_present():
        raise RuntimeError(f"Refusing to remove unmanaged drop-in: {DROPIN_FILE}")
    DROPIN_FILE.unlink(missing_ok=True)
    TOKEN_FILE.unlink(missing_ok=True)
    _restart()
    if not quiet:
        print("Office canary disabled; control gates returned to service defaults.")


def enable() -> None:
    _require_root()
    _run("systemctl", "is-active", "--quiet", SERVICE)
    if DROPIN_FILE.exists() and not _managed_dropin_present():
        raise RuntimeError(f"Refusing to overwrite unmanaged drop-in: {DROPIN_FILE}")
    device = _device()
    _validate_identity(device)
    _validate_pre_activation(_readiness())
    token = secrets.token_urlsafe(48)
    CRED_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(CRED_DIR, 0o700)
    DROPIN_DIR.mkdir(parents=True, exist_ok=True, mode=0o755)
    os.chmod(DROPIN_DIR, 0o755)
    _atomic_write(TOKEN_FILE, token, 0o600)
    _atomic_write(DROPIN_FILE, _dropin_text(), 0o644)
    try:
        _restart()
        post = _readiness()
        _validate_post_activation(post, _api("/control-policy"))
    except Exception:
        disable(quiet=True)
        raise
    print("Office canary ARMED but not executed.")
    print(f"Target: {EXPECTED_IP} / {EXPECTED_MAC} / {EXPECTED_MODEL}")
    print("Scope: kasa-local + power.set + Office device ID only")
    print("Next step still requires a one-time control grant and explicit execution.")


def status() -> None:
    device = _device()
    _validate_identity(device)
    result = _readiness()
    summary = {
        "device": result.get("device_name"),
        "expected_ip_matches": result.get("expected_ip_matches"),
        "expected_mac_matches": result.get("expected_mac_matches"),
        "current_value": result.get("current_value"),
        "desired_value": result.get("desired_value"),
        "state_fresh": result.get("state_fresh"),
        "activation_ready": result.get("activation_ready"),
        "blockers": result.get("blockers"),
    }
    print(json.dumps(summary, indent=2))


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    if action == "enable":
        enable()
    elif action == "disable":
        disable()
    elif action == "status":
        status()
    else:
        raise SystemExit("usage: office_canary.py [enable|disable|status]")


if __name__ == "__main__":
    main()
