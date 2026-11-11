#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from iot_discovery.lg_webos_runtime import (
    LGWebOSCertificateMismatch,
    normalize_certificate_sha256,
    pair_lg_webos_client,
)

SERVICE = "iot-discovery.service"
CRED_DIR = Path("/etc/iot-discovery/credentials")
DROPIN_DIR = Path(f"/etc/systemd/system/{SERVICE}.d")
DROPIN_FILE = DROPIN_DIR / "lg-webos-credentials.conf"
LEGACY_KEY_FILE = CRED_DIR / "lg_webos_client_key"
LEGACY_PIN_FILE = CRED_DIR / "lg_webos_cert_sha256"
DEVICE_KEY_PREFIX = "lg_webos_client_key_"
DEVICE_PIN_PREFIX = "lg_webos_cert_sha256_"
_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _run(*args: str) -> None:
    subprocess.run(args, check=True)


def _validated_device_id(value: str) -> str:
    device_id = str(value or "").strip()
    if not _DEVICE_ID_RE.fullmatch(device_id):
        raise ValueError(
            "LG device ID must use only letters, digits, dot, underscore, or hyphen."
        )
    return device_id


def _device_key_file(device_id: str) -> Path:
    return CRED_DIR / f"{DEVICE_KEY_PREFIX}{_validated_device_id(device_id)}"


def _device_pin_file(device_id: str) -> Path:
    return CRED_DIR / f"{DEVICE_PIN_PREFIX}{_validated_device_id(device_id)}"


def _device_credential_ids() -> list[str]:
    if not CRED_DIR.exists():
        return []
    key_ids = {
        path.name[len(DEVICE_KEY_PREFIX):]
        for path in CRED_DIR.glob(f"{DEVICE_KEY_PREFIX}*")
        if path.is_file() and path.name[len(DEVICE_KEY_PREFIX):]
    }
    pin_ids = {
        path.name[len(DEVICE_PIN_PREFIX):]
        for path in CRED_DIR.glob(f"{DEVICE_PIN_PREFIX}*")
        if path.is_file() and path.name[len(DEVICE_PIN_PREFIX):]
    }
    incomplete = sorted(key_ids ^ pin_ids)
    if incomplete:
        raise RuntimeError(
            "Incomplete LG per-device credential pair(s): " + ", ".join(incomplete)
        )
    return sorted(key_ids & pin_ids)


def _write_secret(path: Path, value: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, value.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    os.chown(path, 0, 0)


def _read_required_secret(path: Path, label: str) -> str:
    try:
        value = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as exc:
        raise RuntimeError(f"Unable to read {label}.") from exc
    if not value:
        raise RuntimeError(f"{label} is empty.")
    return value


def _dropin_text() -> str | None:
    device_ids = _device_credential_ids()
    lines = ["[Service]"]
    if device_ids:
        for device_id in device_ids:
            key_file = _device_key_file(device_id)
            pin_file = _device_pin_file(device_id)
            lines.append(
                f"LoadCredential={DEVICE_KEY_PREFIX}{device_id}:{key_file}"
            )
            lines.append(
                f"LoadCredential={DEVICE_PIN_PREFIX}{device_id}:{pin_file}"
            )
    elif LEGACY_KEY_FILE.exists() or LEGACY_PIN_FILE.exists():
        if not LEGACY_KEY_FILE.exists() or not LEGACY_PIN_FILE.exists():
            raise RuntimeError("Legacy LG credential pair is incomplete.")
        lines.append(f"LoadCredential=lg_webos_client_key:{LEGACY_KEY_FILE}")
        lines.append(f"LoadCredential=lg_webos_cert_sha256:{LEGACY_PIN_FILE}")
    else:
        return None
    return "\n".join(lines) + "\n"


def _write_dropin() -> None:
    DROPIN_DIR.mkdir(parents=True, exist_ok=True)
    text = _dropin_text()
    if text is None:
        try:
            DROPIN_FILE.unlink()
        except FileNotFoundError:
            pass
        return
    DROPIN_FILE.write_text(text, encoding="utf-8")
    os.chmod(DROPIN_FILE, 0o644)


def _restart_service() -> None:
    _run("systemctl", "daemon-reload")
    _run("systemctl", "restart", SERVICE)
    _run("systemctl", "is-active", "--quiet", SERVICE)


def _remove_all() -> None:
    paths = [LEGACY_KEY_FILE, LEGACY_PIN_FILE, DROPIN_FILE]
    if CRED_DIR.exists():
        paths.extend(CRED_DIR.glob(f"{DEVICE_KEY_PREFIX}*"))
        paths.extend(CRED_DIR.glob(f"{DEVICE_PIN_PREFIX}*"))
    for path in paths:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    _restart_service()
    print("All LG webOS credentials removed; service restarted closed.")


def _remove_device(device_id: str) -> None:
    device_id = _validated_device_id(device_id)
    # Validate before deleting anything: a partial installation must not leave
    # the running service and on-disk credential configuration out of sync.
    device_ids = _device_credential_ids()
    if device_id not in device_ids:
        raise SystemExit(f"No LG per-device credentials exist for {device_id}.")
    if len(device_ids) == 1 and (LEGACY_KEY_FILE.exists() or LEGACY_PIN_FILE.exists()):
        raise SystemExit(
            "Removing the last per-device credential would reactivate retained "
            "legacy credentials. Use --remove to explicitly remove all LG credentials."
        )
    removed = False
    for path in (_device_key_file(device_id), _device_pin_file(device_id)):
        try:
            path.unlink()
            removed = True
        except FileNotFoundError:
            pass
    if not removed:
        raise SystemExit(f"No LG per-device credentials exist for {device_id}.")
    _write_dropin()
    _restart_service()
    print(f"LG webOS credentials removed for device {device_id}; service restarted.")


def _adopt_legacy(device_id: str, *, replace: bool) -> None:
    device_id = _validated_device_id(device_id)
    key_file = _device_key_file(device_id)
    pin_file = _device_pin_file(device_id)
    if not LEGACY_KEY_FILE.exists() or not LEGACY_PIN_FILE.exists():
        raise SystemExit("Complete legacy LG webOS credentials are required for adoption.")
    if not replace and (key_file.exists() or pin_file.exists()):
        raise SystemExit(
            f"Per-device LG credentials already exist for {device_id}; use --replace deliberately."
        )
    client_key = _read_required_secret(LEGACY_KEY_FILE, "legacy LG client key")
    expected_pin = normalize_certificate_sha256(
        _read_required_secret(LEGACY_PIN_FILE, "legacy LG certificate pin")
    )
    CRED_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(CRED_DIR, 0o700)
    os.chown(CRED_DIR, 0, 0)
    _write_secret(key_file, client_key)
    _write_secret(pin_file, expected_pin)
    _write_dropin()
    _restart_service()
    print(f"Legacy LG webOS credential adopted for device {device_id}.")
    print("Client key was not printed. Legacy source files were left untouched but are no longer loaded.")


async def _pair(args: argparse.Namespace) -> None:
    expected_pin = normalize_certificate_sha256(args.expected_cert_sha256)
    device_id = _validated_device_id(args.device_id) if args.device_id else None
    existing_device_ids = _device_credential_ids()
    if existing_device_ids and device_id is None:
        raise SystemExit(
            "Per-device LG credential mode is active; --device-id is required for pairing."
        )

    if device_id is None:
        key_file = LEGACY_KEY_FILE
        pin_file = LEGACY_PIN_FILE
    else:
        key_file = _device_key_file(device_id)
        pin_file = _device_pin_file(device_id)

    if not args.replace and (key_file.exists() or pin_file.exists()):
        scope = device_id or "legacy/global"
        raise SystemExit(
            f"LG webOS credential artifacts already exist for {scope}; use --replace deliberately."
        )

    result = await pair_lg_webos_client(
        args.ip,
        expected_pin,
        timeout=args.connect_timeout,
        pairing_timeout=args.pairing_timeout,
    )
    if not result.paired or not result.client_key:
        reason = result.error or "pairing_failed"
        raise SystemExit(f"LG webOS pairing failed: {reason}")
    if result.certificate_sha256 != expected_pin:
        raise LGWebOSCertificateMismatch("Certificate changed during pairing.")

    CRED_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(CRED_DIR, 0o700)
    os.chown(CRED_DIR, 0, 0)
    DROPIN_DIR.mkdir(parents=True, exist_ok=True)
    _write_secret(key_file, result.client_key)
    _write_secret(pin_file, expected_pin)
    _write_dropin()
    _restart_service()
    scope = f"device {device_id}" if device_id else "legacy/global scope"
    print(f"LG webOS paired for {scope} and stored via root-owned systemd credentials.")
    print("Client key was not printed. Physical-control gates were not changed.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Pair LG webOS TVs for certificate-pinned read-only state access."
    )
    parser.add_argument("--ip", help="Exact LG TV IPv4 address")
    parser.add_argument(
        "--expected-cert-sha256",
        help="Previously verified TV TLS certificate SHA-256",
    )
    parser.add_argument(
        "--device-id",
        help="Stable Project iOt device ID for per-device credentials",
    )
    parser.add_argument("--connect-timeout", type=float, default=3.0)
    parser.add_argument("--pairing-timeout", type=float, default=45.0)
    parser.add_argument("--replace", action="store_true", help="Replace existing credential artifacts")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--remove", action="store_true", help="Remove all LG credentials")
    action.add_argument("--remove-device", help="Remove credentials for one Project iOt device ID")
    action.add_argument(
        "--adopt-legacy-for-device",
        help="Copy the existing legacy credential pair into one device-specific credential",
    )
    args = parser.parse_args()

    if os.geteuid() != 0:
        raise SystemExit("Run this helper with sudo/root privileges.")
    _run("systemctl", "--no-pager", "cat", SERVICE)

    if args.remove:
        _remove_all()
        return 0
    if args.remove_device:
        _remove_device(args.remove_device)
        return 0
    if args.adopt_legacy_for_device:
        _adopt_legacy(args.adopt_legacy_for_device, replace=args.replace)
        return 0
    if not args.ip or not args.expected_cert_sha256:
        parser.error(
            "--ip and --expected-cert-sha256 are required for pairing unless a maintenance action is used"
        )
    asyncio.run(_pair(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
