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


def _baseline_matches(session: dict, values: dict) -> bool:
    if values.get(session["state_key"]) != session["baseline_value"]:
        return False
    return all(
        values.get(key) == expected
        for key, expected in (session.get("baseline_state") or {}).items()
    )


def _current(session: dict) -> object:
    values = _provider_values(session)
    key = session["state_key"]
    if key not in values:
        raise RuntimeError(f"Normalized session state is unavailable: {key}")
    return values[key]


def _issue_and_execute(
    session: dict, operation: str, parameters: dict, token: str,
) -> None:
    allowed = set(session.get("allowed_operations") or [session["operation"]])
    if operation not in allowed:
        raise RuntimeError(f"Session does not authorize recovery operation: {operation}")
    command = {"operation": operation, "parameters": parameters}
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


def _verify_primary(session: dict, desired: object, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    last = None
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            last = _current(session)
            last_error = None
            if last == desired:
                return
        except Exception as exc:
            last_error = exc
        time.sleep(0.25)
    if last_error is not None:
        raise RuntimeError(f"State verification failed after provider errors: {last_error}") from last_error
    raise RuntimeError(f"Session state did not verify target {desired!r}; last={last!r}")


def _verify_baseline(session: dict, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    last_values: dict | None = None
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            last_values = _provider_values(session)
            last_error = None
            if _baseline_matches(session, last_values):
                return
        except Exception as exc:
            last_error = exc
        time.sleep(0.25)
    if last_error is not None:
        raise RuntimeError(f"Baseline verification failed after provider errors: {last_error}") from last_error
    raise RuntimeError(f"Captured baseline was not restored; last={last_values!r}")


def _run_recovery(session: dict, token: str) -> None:
    commands = session.get("recovery_commands") or [
        {"operation": session["operation"], "parameters": session["baseline_parameters"]}
    ]
    command_errors: list[Exception] = []
    for command in commands:
        try:
            _issue_and_execute(
                session, str(command["operation"]), dict(command.get("parameters") or {}), token
            )
        except Exception as exc:
            command_errors.append(exc)
    try:
        _verify_baseline(session)
    except Exception as verify_error:
        if command_errors:
            raise RuntimeError(
                f"Recovery commands reported {len(command_errors)} error(s) and baseline verification failed: {verify_error}"
            ) from verify_error
        raise


def _disarm_and_verify(session: dict) -> None:
    canary.disable(quiet=True)
    _verify_baseline(session)


def _validate_armed(manifest: dict) -> dict:
    profile = manifest["profile"]
    session = manifest["session"]
    canary._validate_post_activation(profile["profile_id"], session)
    values = _provider_values(session)
    if not _baseline_matches(session, values):
        raise RuntimeError(f"Session must begin at its captured baseline; got {values!r}.")
    return session


def main() -> None:
    canary._require_root()
    manifest = canary.load_manifest()
    token = canary.load_token()
    session = _validate_armed(manifest)
    baseline = session["baseline_value"]
    target = session["target_value"]
    print(
        f"Initial baseline verified: {session['state_key']}={baseline!r}; "
        f"baseline_state={session.get('baseline_state') or {}}",
        flush=True,
    )
    recovered = False
    try:
        _issue_and_execute(
            session, session["operation"], session["target_parameters"], token
        )
        _verify_primary(session, target)
        print(f"Target verified: {session['state_key']}={target!r}", flush=True)
        _run_recovery(session, token)
        recovered = True
        print("Captured baseline restored and verified.", flush=True)
    except Exception:
        print("Attempting full automatic recovery to captured baseline...", flush=True)
        try:
            _run_recovery(session, token)
            recovered = True
            print("Recovery baseline verified.", flush=True)
        except Exception as recovery:
            print(f"RECOVERY FAILED: {type(recovery).__name__}: {recovery}", flush=True)
        if recovered:
            _disarm_and_verify(session)
            print("Safe-control canary disarmed after recovery.", flush=True)
        else:
            print("Safe-control canary remains ARMED for recovery.", flush=True)
        raise
    _disarm_and_verify(session)
    print("Safe-control canary disarmed and baseline re-verified.", flush=True)
    print("Physical control round trip PASSED.", flush=True)


if __name__ == "__main__":
    main()
