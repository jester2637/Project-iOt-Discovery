#!/usr/bin/env python3
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import time
from urllib import request

import office_canary as canary

BASE_URL = canary.BASE_URL
DEVICE_ID = canary.DEVICE_ID
TOKEN_FILE = canary.TOKEN_FILE
OPERATION = canary.OPERATION


def _api(path: str, *, method: str = "GET", payload: dict | None = None, headers: dict | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    merged_headers = {"Content-Type": "application/json"}
    if headers:
        merged_headers.update(headers)
    req = request.Request(BASE_URL + path, data=data, method=method, headers=merged_headers)
    with request.urlopen(req, timeout=10) as response:
        return json.loads(response.read().decode())


def _require_root() -> None:
    if os.geteuid() != 0:
        raise SystemExit(
            "Run with sudo: sudo .venv/bin/python scripts/office_canary_roundtrip.py"
        )


def _load_token() -> str:
    _require_root()
    info = TOKEN_FILE.stat()
    if not stat.S_ISREG(info.st_mode):
        raise RuntimeError("Office canary control token is not a regular file.")
    if info.st_uid != 0 or (info.st_mode & 0o077):
        raise RuntimeError("Office canary control token permissions are unsafe.")
    token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if not token:
        raise RuntimeError("Office canary control token is unavailable.")
    return token


def _power_state() -> bool:
    result = _api(f"/devices/{DEVICE_ID}/providers/kasa-local/state")
    value = (result.get("normalized_values") or {}).get("power.on")
    if type(value) is not bool:
        raise RuntimeError("Fresh Kasa power state is unavailable.")
    return value


def _issue_grant(desired: bool, token: str) -> str:
    command = {"operation": OPERATION, "parameters": {"on": desired}}
    result = _api(
        f"/devices/{DEVICE_ID}/control-grant",
        method="POST",
        payload=command,
        headers={"Authorization": f"Bearer {token}"},
    )
    grant = result.get("grant")
    if not isinstance(grant, str) or not grant:
        raise RuntimeError("Control grant was not issued.")
    return grant


def _execute(desired: bool, grant: str) -> None:
    command = {"operation": OPERATION, "parameters": {"on": desired}}
    result = _api(
        f"/devices/{DEVICE_ID}/execute",
        method="POST",
        payload=command,
        headers={"X-Control-Grant": grant},
    )
    if result.get("executed") is not True:
        raise RuntimeError("Control executor did not report execution.")


def _verify(desired: bool, timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = _power_state()
        if last is desired:
            return
        time.sleep(0.25)
    raise RuntimeError(f"Office did not verify power.on={desired}; last={last!r}.")


def _transition(desired: bool, token: str) -> None:
    grant = _issue_grant(desired, token)
    _execute(desired, grant)
    _verify(desired)


def _validate_armed() -> None:
    device = canary._device()
    canary._validate_identity(device)
    readiness = canary._readiness()
    policy = canary._api("/control-policy")
    canary._validate_post_activation(readiness, policy)
    if readiness.get("current_value") is not True:
        raise RuntimeError("Office must begin the round trip ON.")


def main() -> None:
    token = _load_token()
    _validate_armed()
    print("Initial state: ON verified", flush=True)
    returned_on = False
    try:
        _transition(False, token)
        print("OFF verified", flush=True)
        _transition(True, token)
        returned_on = True
        print("ON verified", flush=True)
    except Exception:
        try:
            current = _power_state()
        except Exception:
            current = None
        if current is False:
            print("Attempting automatic recovery to ON...", flush=True)
            try:
                _transition(True, token)
                returned_on = True
                print("Recovery: ON verified", flush=True)
            except Exception as recovery:
                print(f"RECOVERY FAILED: {type(recovery).__name__}: {recovery}", flush=True)
        if returned_on:
            canary.disable()
            print("Canary disarmed after recovery.", flush=True)
        else:
            print("Canary remains ARMED for recovery.", flush=True)
        raise
    canary.disable()
    print("Canary disarmed.", flush=True)
    print("OFF/ON physical control round trip PASSED.", flush=True)


if __name__ == "__main__":
    main()
