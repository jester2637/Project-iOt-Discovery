#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import secrets
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from iot_discovery.operator_sessions import (  # noqa: E402
    OperatorSessionPolicy,
    current_operator_session_policy,
    pairing_file_path,
    token_digest,
)

MANAGED_OPERATOR_DROPIN = Path("/etc/systemd/system/iot-discovery.service.d/operator-sessions.conf")
MANAGED_MARKER = "# Managed by Project iOt Discovery operator-session installer"
_SERVICE_ENV_NAMES = {
    "IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED",
    "IOT_DISCOVERY_OPERATOR_SESSION_TTL",
    "IOT_DISCOVERY_OPERATOR_PAIRING_TTL",
    "IOT_DISCOVERY_OPERATOR_PAIRING_FILE",
    "IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST",
    "IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_TTL",
    "IOT_DISCOVERY_OPERATOR_SESSION_STORE",
}


def _managed_operator_environment(path: Path | None = None) -> dict[str, str]:
    path = path or MANAGED_OPERATOR_DROPIN
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return {}
    if MANAGED_MARKER not in lines:
        return {}
    values: dict[str, str] = {}
    for line in lines:
        if not line.startswith("Environment="):
            continue
        entry = line.removeprefix("Environment=")
        if "=" not in entry:
            continue
        name, value = entry.split("=", 1)
        if name in _SERVICE_ENV_NAMES:
            values[name] = value
    return values


def _bounded_service_int(values: dict[str, str], name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(values.get(name, "") or default)
    except ValueError:
        value = default
    return max(low, min(high, value))


def effective_pairing_context() -> tuple[OperatorSessionPolicy, Path, str]:
    policy = current_operator_session_policy()
    path = pairing_file_path()
    explicit = os.environ.get("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "").strip()
    if explicit:
        return policy, path, "process environment"
    values = _managed_operator_environment()
    if values.get("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED") != "1":
        return policy, path, "disabled"
    policy = OperatorSessionPolicy(
        enabled=True,
        ttl_seconds=_bounded_service_int(values, "IOT_DISCOVERY_OPERATOR_SESSION_TTL", 900, 60, 3600),
        pairing_ttl_seconds=_bounded_service_int(values, "IOT_DISCOVERY_OPERATOR_PAIRING_TTL", 120, 30, 600),
        local_panel_persistence_enabled=(
            values.get("IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST") == "1"
        ),
        local_panel_ttl_seconds=_bounded_service_int(
            values, "IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_TTL", 2592000, 3600, 7776000
        ),
    )
    if not os.environ.get("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", "").strip():
        configured_path = values.get("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", "").strip()
        if configured_path:
            path = Path(configured_path)
    return policy, path, "managed systemd drop-in"


def main() -> None:
    policy, path, source = effective_pairing_context()
    if not policy.enabled:
        raise SystemExit("Operator sessions are disabled. Enable them before generating a pairing ticket.")
    path.parent.mkdir(parents=True, exist_ok=True)
    token = f"{secrets.randbelow(1_000_000):06d}"
    now = time.time()
    payload = {
        "version": 1,
        "token_digest": token_digest(token),
        "created_at": now,
        "expires_at": now + policy.pairing_ttl_seconds,
    }
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.chmod(temp, 0o600)
    temp.replace(path)
    print("One-time operator pairing PIN (expires in %ss):" % policy.pairing_ttl_seconds)
    print(token)
    print("The token is stored only as a digest on disk and is consumed after one successful pairing.")
    print("Non-loopback pairing requires HTTPS.")
    print(f"Operator policy source: {source}.")


if __name__ == "__main__":
    main()
