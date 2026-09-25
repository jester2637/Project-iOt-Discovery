#!/usr/bin/env python3
from __future__ import annotations

import time

import safe_control_canary as canary


def _provider_values(session: dict) -> dict:
    result = canary._api(
        f"/devices/{session['device_id']}/providers/{session['state_provider_id']}/state"
    )
    values = result.get("normalized_values")
    if not isinstance(values, dict):
        raise RuntimeError("Normalized provider state is unavailable.")
    return values


def _assert_guard(session: dict, values: dict) -> None:
    for key, expected in (session.get("guard_state") or {}).items():
        if values.get(key) != expected:
            raise RuntimeError(
                f"Guard state changed unexpectedly: {key} expected {expected!r}, got {values.get(key)!r}"
            )


def _current(session: dict) -> object:
    values = _provider_values(session)
    _assert_guard(session, values)
    key = session["state_key"]
    if key not in values:
        raise RuntimeError(f"Normalized session state is unavailable: {key}")
    return values[key]


def _issue_and_execute(session: dict, parameters: dict, token: str) -> None:
    command = {"operation": session["operation"], "parameters": parameters}
    grant_result = canary._api(
        f"/devices/{session['device_id']}/control-grant",
        method="POST", payload=command,
        headers={"Authorization": f"Bearer {token}"},
    )
    grant = grant_result.get("grant")
    if not isinstance(grant, str) or not grant:
        raise RuntimeError("Control grant was not issued.")
    result = canary._api(
        f"/devices/{session['device_id']}/execute",
        method="POST", payload=command,
        headers={"X-Control-Grant": grant},
    )
    if result.get("executed") is not True:
        raise RuntimeError("Control executor did not report execution.")


def _verify(session: dict, desired: object, timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = _current(session)
        if last == desired:
            return
        time.sleep(0.25)
    raise RuntimeError(f"Session state did not verify target {desired!r}; last={last!r}")


def _transition(session: dict, parameters: dict, desired: object, token: str) -> None:
    _issue_and_execute(session, parameters, token)
    _verify(session, desired)


def _disarm_and_verify(session: dict, baseline: object) -> None:
    canary.disable(quiet=True)
    _verify(session, baseline)


def _validate_armed(manifest: dict) -> dict:
    profile = manifest["profile"]
    session = manifest["session"]
    canary._validate_post_activation(profile["profile_id"], session)
    current = _current(session)
    if current != session["baseline_value"]:
        raise RuntimeError(
            f"Session must begin at captured baseline {session['baseline_value']!r}; got {current!r}."
        )
    return session


def main() -> None:
    canary._require_root()
    manifest = canary.load_manifest()
    token = canary.load_token()
    session = _validate_armed(manifest)
    baseline = session["baseline_value"]
    target = session["target_value"]
    print(f"Initial baseline verified: {session['state_key']}={baseline!r}", flush=True)
    returned = False
    try:
        _transition(session, session["target_parameters"], target, token)
        print(f"Target verified: {session['state_key']}={target!r}", flush=True)
        _transition(session, session["baseline_parameters"], baseline, token)
        returned = True
        print(f"Baseline restored: {session['state_key']}={baseline!r}", flush=True)
    except Exception:
        try:
            current = _current(session)
        except Exception:
            current = None
        if current != baseline:
            print("Attempting automatic recovery to captured baseline...", flush=True)
            try:
                _transition(session, session["baseline_parameters"], baseline, token)
                returned = True
                print("Recovery baseline verified.", flush=True)
            except Exception as recovery:
                print(f"RECOVERY FAILED: {type(recovery).__name__}: {recovery}", flush=True)
        else:
            returned = True
        if returned:
            _disarm_and_verify(session, baseline)
            print("Safe-control canary disarmed after recovery.", flush=True)
        else:
            print("Safe-control canary remains ARMED for recovery.", flush=True)
        raise
    _disarm_and_verify(session, baseline)
    print("Safe-control canary disarmed and baseline re-verified.", flush=True)
    print("Physical control round trip PASSED.", flush=True)


if __name__ == "__main__":
    main()
