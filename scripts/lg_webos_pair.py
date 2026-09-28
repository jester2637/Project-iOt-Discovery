#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import os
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
KEY_FILE = CRED_DIR / "lg_webos_client_key"
PIN_FILE = CRED_DIR / "lg_webos_cert_sha256"


def _run(*args: str) -> None:
    subprocess.run(args, check=True)


def _write_secret(path: Path, value: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, value.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    os.chown(path, 0, 0)


def _restart_service() -> None:
    _run("systemctl", "daemon-reload")
    _run("systemctl", "restart", SERVICE)
    _run("systemctl", "is-active", "--quiet", SERVICE)


def _remove() -> None:
    for path in (KEY_FILE, PIN_FILE, DROPIN_FILE):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    _restart_service()
    print("LG webOS credentials removed; service restarted closed.")


async def _pair(args: argparse.Namespace) -> None:
    expected_pin = normalize_certificate_sha256(args.expected_cert_sha256)
    if not args.replace and any(path.exists() for path in (KEY_FILE, PIN_FILE, DROPIN_FILE)):
        raise SystemExit("LG webOS credential artifacts already exist; use --replace deliberately.")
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
    _write_secret(KEY_FILE, result.client_key)
    _write_secret(PIN_FILE, expected_pin)
    DROPIN_FILE.write_text(
        "[Service]\n"
        f"LoadCredential=lg_webos_client_key:{KEY_FILE}\n"
        f"LoadCredential=lg_webos_cert_sha256:{PIN_FILE}\n",
        encoding="utf-8",
    )
    os.chmod(DROPIN_FILE, 0o644)
    _restart_service()
    print("LG webOS paired and stored via root-owned systemd credentials.")
    print("Client key was not printed. Physical-control gates were not changed.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Pair one LG webOS TV for certificate-pinned read-only state access."
    )
    parser.add_argument("--ip", help="Exact LG TV IPv4 address")
    parser.add_argument("--expected-cert-sha256", help="Previously verified TV TLS certificate SHA-256")
    parser.add_argument("--connect-timeout", type=float, default=3.0)
    parser.add_argument("--pairing-timeout", type=float, default=45.0)
    parser.add_argument("--replace", action="store_true", help="Replace existing LG credential artifacts")
    parser.add_argument("--remove", action="store_true", help="Remove LG credentials and restart closed")
    args = parser.parse_args()

    if os.geteuid() != 0:
        raise SystemExit("Run this helper with sudo/root privileges.")
    _run("systemctl", "cat", SERVICE)
    if args.remove:
        _remove()
        return 0
    if not args.ip or not args.expected_cert_sha256:
        parser.error("--ip and --expected-cert-sha256 are required unless --remove is used")
    asyncio.run(_pair(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
