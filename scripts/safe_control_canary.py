#!/usr/bin/env python3
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import ssl
import stat
import subprocess
import sys
import tempfile
import time
from urllib import error, request

SERVICE = "iot-discovery.service"
UNIT_FILE = Path(f"/etc/systemd/system/{SERVICE}")
PERSISTENT_DROPIN_DIR = Path(f"/etc/systemd/system/{SERVICE}.d")
PERSISTENT_CRED_DIR = Path("/etc/iot-discovery/credentials")
RUNTIME_ROOT = Path("/run/iot-discovery-safe-control")
DROPIN_DIR = Path(f"/run/systemd/system/{SERVICE}.d")
CRED_DIR = RUNTIME_ROOT
HTTP_BASE_URL = "http://127.0.0.1:8080"
HTTPS_BASE_URL = "https://127.0.0.1:8080"
TLS_CA_CERT = Path(__file__).resolve().parents[1] / "data" / "tls" / "local-ca.crt"
TOKEN_FILE = CRED_DIR / "safe_control_canary_token"
MANIFEST_FILE = CRED_DIR / "safe_control_session.json"
DROPIN_FILE = DROPIN_DIR / "safe-control-canary.conf"
TLS_DROPIN_FILE = PERSISTENT_DROPIN_DIR / "tls.conf"
LEGACY_DROPIN_FILE = PERSISTENT_DROPIN_DIR / "office-canary.conf"
LEGACY_TOKEN_FILE = PERSISTENT_CRED_DIR / "office_canary_control_token"
LEGACY_SAFE_DROPIN_FILE = PERSISTENT_DROPIN_DIR / "safe-control-canary.conf"
LEGACY_SAFE_TOKEN_FILE = PERSISTENT_CRED_DIR / "safe_control_canary_token"
LEGACY_SAFE_MANIFEST_FILE = PERSISTENT_CRED_DIR / "safe_control_session.json"
EXPIRY_UNIT = "iot-discovery-safe-control-expiry"
DEFAULT_LEASE_SECONDS = 900
MIN_LEASE_SECONDS = 60
MAX_LEASE_SECONDS = 3600
MARKER = "# Project iOt Discovery safe-control canary - managed file"
SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.:-]+$")
SAFE_ENV = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _api_transport():
    if not TLS_DROPIN_FILE.exists():
        return HTTP_BASE_URL, None
    if not TLS_CA_CERT.is_file():
        raise RuntimeError("Managed TLS is enabled but the local CA certificate is missing.")
    context = ssl.create_default_context(cafile=str(TLS_CA_CERT))
    context.check_hostname = False
    return HTTPS_BASE_URL, context


def _api(path: str, *, method: str = "GET", payload: dict | None = None, headers: dict | None = None):
    if payload is None:
        data = b"" if method == "POST" else None
    else:
        data = json.dumps(payload).encode()
    merged = {"Content-Type": "application/json"}
    if headers:
        merged.update(headers)
    base_url, context = _api_transport()
    req = request.Request(base_url + path, data=data, method=method, headers=merged)
    with request.urlopen(req, timeout=10, context=context) as response:
        return json.loads(response.read().decode())


def _run(*args: str) -> None:
    subprocess.run(args, check=True)


def _bounded_lease_seconds(value: int | str) -> int:
    try:
        seconds = int(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("Safe-control lease must be an integer number of seconds.") from exc
    if not MIN_LEASE_SECONDS <= seconds <= MAX_LEASE_SECONDS:
        raise RuntimeError(
            f"Safe-control lease must be between {MIN_LEASE_SECONDS} and {MAX_LEASE_SECONDS} seconds."
        )
    return seconds


def _cancel_expiry_timer() -> None:
    for unit in (f"{EXPIRY_UNIT}.timer", f"{EXPIRY_UNIT}.service"):
        subprocess.run(
            ["systemctl", "stop", unit], check=False,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["systemctl", "reset-failed", unit], check=False,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )


def _schedule_expiry(lease_seconds: int) -> None:
    lease_seconds = _bounded_lease_seconds(lease_seconds)
    _cancel_expiry_timer()
    _run(
        "systemd-run", "--quiet", "--collect", f"--unit={EXPIRY_UNIT}",
        f"--on-active={lease_seconds}s", "--timer-property=AccuracySec=1s",
        "--property=Type=oneshot", str(Path(sys.executable).resolve()),
        str(Path(__file__).resolve()), "disable", "--expired",
    )


def _require_root() -> None:
    if os.geteuid() != 0:
        raise SystemExit("Run safe_control_canary.py with sudo.")


def _managed_dropin_present(path: Path = DROPIN_FILE) -> bool:
    try:
        return path.read_text(encoding="utf-8").startswith(MARKER)
    except OSError:
        return False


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


def _profile_plan(profile_id: str) -> dict:
    _assert_safe_value("profile", profile_id)
    profiles = _api("/control-session-profiles")
    profile = next((row for row in profiles if row.get("profile_id") == profile_id), None)
    if profile is None:
        raise RuntimeError(f"Unknown registered safe-control profile: {profile_id}")
    provider = profile.get("state_provider_id") or profile.get("adapter_id")
    if not isinstance(provider, str) or not provider:
        raise RuntimeError("Registered profile has no valid state provider.")
    device_id = str(profile.get("device_id") or "")
    _assert_safe_value("device", device_id)
    _assert_safe_value("provider", provider)
    _api(f"/devices/{device_id}/providers/{provider}/state")
    plan = _api(f"/control-session-profiles/{profile_id}/plan", method="POST")
    planned_profile = plan.get("profile") or {}
    critical = ("profile_id", "device_id", "adapter_id", "operation", "state_provider_id",
                "target_parameters", "expected_ip", "expected_mac", "expected_model", "required_state")
    if any(planned_profile.get(key) != profile.get(key) for key in critical):
        raise RuntimeError("Safe-control catalog and plan profile are inconsistent.")
    if set(planned_profile.get("required_capabilities") or []) != set(profile.get("required_capabilities") or []):
        raise RuntimeError("Safe-control catalog and plan capabilities are inconsistent.")
    return plan


def _executor(adapter_id: str) -> dict:
    rows = _api("/control-executors")
    match = next((row for row in rows if row.get("adapter_id") == adapter_id), None)
    if match is None or match.get("implemented") is not True:
        raise RuntimeError(f"No implemented control executor for {adapter_id}.")
    enable_env = match.get("enable_env")
    if enable_env is not None and not SAFE_ENV.fullmatch(str(enable_env)):
        raise RuntimeError("Executor provider-gate environment name is unsafe.")
    return match


def _assert_safe_value(label: str, value: str) -> None:
    if not SAFE_VALUE.fullmatch(value):
        raise RuntimeError(f"Unsafe {label} value in registered profile: {value!r}")


def _validate_no_conflicting_artifacts() -> None:
    if DROPIN_FILE.exists() or TOKEN_FILE.exists() or MANIFEST_FILE.exists():
        raise RuntimeError("A safe-control canary artifact already exists; disable it first.")
    if LEGACY_SAFE_DROPIN_FILE.exists() or LEGACY_SAFE_TOKEN_FILE.exists() or LEGACY_SAFE_MANIFEST_FILE.exists():
        raise RuntimeError("Persistent safe-control artifacts from an older release must be disabled first.")
    if LEGACY_DROPIN_FILE.exists() or LEGACY_TOKEN_FILE.exists():
        raise RuntimeError("Legacy Office canary artifacts must be removed before generic arming.")


def _validate_no_external_operator_control_config() -> None:
    names = (
        "IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED",
        "IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES",
    )
    candidates = [UNIT_FILE]
    for directory in (PERSISTENT_DROPIN_DIR, DROPIN_DIR):
        if directory.exists():
            candidates.extend(sorted(directory.glob("*.conf")))
    for path in candidates:
        if path == DROPIN_FILE or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise RuntimeError(f"Could not inspect operator-control config: {path}") from exc
        if any(name in text for name in names):
            raise RuntimeError(f"External operator-control configuration must be removed before arming: {path}")


def _validate_closed_policy() -> None:
    policy = _api("/control-policy")
    if policy.get("enabled"):
        raise RuntimeError("Refusing to arm while another control policy is enabled.")
    for key in ("allowed_devices", "allowed_adapters", "allowed_operations"):
        if policy.get(key):
            raise RuntimeError(f"Refusing to arm with pre-existing control scope: {key}")
    security = _api("/security-policy")
    if security.get("operator_control_broker_enabled"):
        raise RuntimeError("Refusing to arm while the operator control broker is already enabled.")


def _validate_pre_activation(plan: dict) -> dict:
    if plan.get("session_plannable") is not True or not isinstance(plan.get("session"), dict):
        raise RuntimeError("Registered safe-control profile is not currently plannable.")
    readiness = plan.get("readiness") or {}
    checks = {
        "identity_ready": True,
        "expected_ip_matches": True,
        "expected_mac_matches": True,
        "state_fresh": True,
        "change_needed": True,
        "executor_implemented": True,
        "global_control_enabled": False,
        "control_token_configured": False,
    }
    failed = [key for key, expected in checks.items() if readiness.get(key) != expected]
    if failed:
        raise RuntimeError("Pre-activation validation failed: " + ", ".join(failed))
    return plan["session"]


def _dropin_text(
    session: dict, executor: dict, *, operator_profile: str | None = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS, lease_expires_at: float | None = None,
) -> str:
    lease_seconds = _bounded_lease_seconds(lease_seconds)
    if lease_expires_at is None:
        lease_expires_at = time.time() + lease_seconds
    if lease_expires_at <= time.time():
        raise RuntimeError("Safe-control lease expiry must be in the future.")
    device_id = str(session["device_id"])
    adapter_id = str(session["adapter_id"])
    operation = str(session["operation"])
    operations = sorted(str(value) for value in (session.get("allowed_operations") or [operation]))
    for label, value in (("device", device_id), ("adapter", adapter_id), ("operation", operation)):
        _assert_safe_value(label, value)
    for value in operations:
        _assert_safe_value("allowed operation", value)
    lines = [
        MARKER,
        "[Service]",
        f"LoadCredential=control_token:{TOKEN_FILE}",
        "Environment=IOT_DISCOVERY_CONTROL_ENABLED=1",
        f"Environment=IOT_DISCOVERY_CONTROL_ADAPTERS={adapter_id}",
        f"Environment=IOT_DISCOVERY_CONTROL_OPERATIONS={','.join(operations)}",
        f"Environment=IOT_DISCOVERY_CONTROL_DEVICES={device_id}",
        f"Environment=IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS={lease_seconds}",
        f"Environment=IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT={lease_expires_at:.6f}",
    ]
    if operator_profile is not None:
        _assert_safe_value("operator profile", operator_profile)
        lines.extend([
            "Environment=IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED=1",
            f"Environment=IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES={operator_profile}",
        ])
    enable_env = executor.get("enable_env")
    if enable_env:
        lines.append(f"Environment={enable_env}=1")
    lines.append("")
    return "\n".join(lines)


def _write_manifest(
    plan: dict, *, operator_control: bool = False, lease_seconds: int = DEFAULT_LEASE_SECONDS,
    armed_at: float | None = None,
) -> None:
    profile_id = str((plan.get("profile") or {}).get("profile_id") or "")
    lease_seconds = _bounded_lease_seconds(lease_seconds)
    armed_at = time.time() if armed_at is None else armed_at
    payload = {
        "profile": plan["profile"],
        "session": plan["session"],
        "operator_control": {
            "enabled": operator_control,
            "profile_id": profile_id if operator_control else None,
        },
        "lease": {
            "ttl_seconds": lease_seconds,
            "armed_at": armed_at,
            "expires_at": armed_at + lease_seconds,
        },
    }
    _atomic_write(MANIFEST_FILE, json.dumps(payload, indent=2, sort_keys=True) + "\n", 0o600)


def load_token() -> str:
    _require_root()
    info = TOKEN_FILE.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or (info.st_mode & 0o077):
        raise RuntimeError("Safe-control token permissions are unsafe.")
    token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if not token:
        raise RuntimeError("Safe-control token is empty.")
    return token


def load_manifest() -> dict:
    _require_root()
    info = MANIFEST_FILE.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or (info.st_mode & 0o077):
        raise RuntimeError("Safe-control manifest permissions are unsafe.")
    payload = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
    if not isinstance(payload.get("profile"), dict) or not isinstance(payload.get("session"), dict):
        raise RuntimeError("Safe-control manifest is malformed.")
    return payload


def _validate_post_activation(profile_id: str, expected_session: dict, *, operator_control: bool = False) -> None:
    plan = _profile_plan(profile_id)
    readiness = plan.get("readiness") or {}
    session = plan.get("session") or {}
    if plan.get("session_plannable") is not True:
        raise RuntimeError("Post-activation session is no longer plannable.")
    if readiness.get("activation_ready") is not True or readiness.get("blockers"):
        raise RuntimeError("Post-activation readiness did not become clean.")
    for key in ("device_id", "adapter_id", "operation", "target_parameters",
                "baseline_parameters", "state_key", "baseline_state",
                "recovery_commands"):
        if session.get(key) != expected_session.get(key):
            raise RuntimeError(f"Post-activation session changed unexpectedly: {key}")
    if set(session.get("allowed_operations") or []) != set(expected_session.get("allowed_operations") or []):
        raise RuntimeError("Post-activation session changed unexpectedly: allowed_operations")
    policy = _api("/control-policy")
    expected = {"allowed_devices": {session["device_id"]},
                "allowed_adapters": {session["adapter_id"]},
                "allowed_operations": set(session.get("allowed_operations") or [session["operation"]])}
    if policy.get("enabled") is not True:
        raise RuntimeError("Effective control policy is not enabled after arming.")
    for key, wanted in expected.items():
        if set(policy.get(key) or []) != wanted:
            raise RuntimeError(f"Effective control scope mismatch: {key}")
    executor = _executor(session["adapter_id"])
    if executor.get("enabled") is not True:
        raise RuntimeError("Control executor provider gate did not become enabled.")
    if operator_control:
        _validate_no_external_operator_control_config()
    security = _api("/security-policy")
    if bool(security.get("operator_control_broker_enabled")) is not operator_control:
        raise RuntimeError("Operator control broker state does not match requested arming mode.")
    if security.get("operator_control_lease_configured") is not True:
        raise RuntimeError("Safe-control lease is not visible to the running service.")
    if security.get("operator_control_lease_active") is not True:
        raise RuntimeError("Safe-control lease is not active after arming.")


def disable(*, quiet: bool = False, cancel_timer: bool = True) -> None:
    _require_root()
    if DROPIN_FILE.exists() and not _managed_dropin_present(DROPIN_FILE):
        raise RuntimeError(f"Refusing to remove unmanaged drop-in: {DROPIN_FILE}")
    if LEGACY_SAFE_DROPIN_FILE.exists() and not _managed_dropin_present(LEGACY_SAFE_DROPIN_FILE):
        raise RuntimeError(f"Refusing to remove unmanaged legacy drop-in: {LEGACY_SAFE_DROPIN_FILE}")
    if cancel_timer:
        _cancel_expiry_timer()
    DROPIN_FILE.unlink(missing_ok=True)
    TOKEN_FILE.unlink(missing_ok=True)
    MANIFEST_FILE.unlink(missing_ok=True)
    if _managed_dropin_present(LEGACY_SAFE_DROPIN_FILE):
        LEGACY_SAFE_DROPIN_FILE.unlink(missing_ok=True)
        LEGACY_SAFE_TOKEN_FILE.unlink(missing_ok=True)
        LEGACY_SAFE_MANIFEST_FILE.unlink(missing_ok=True)
    _restart()
    policy = _api("/control-policy")
    if policy.get("enabled") or any(policy.get(key) for key in (
        "allowed_devices", "allowed_adapters", "allowed_operations"
    )):
        raise RuntimeError("Control policy did not return to the disabled empty-scope state.")
    security = _api("/security-policy")
    if security.get("operator_control_broker_enabled"):
        raise RuntimeError("Operator control broker did not return to the disabled state.")
    if security.get("operator_control_lease_configured") or security.get("operator_control_lease_active"):
        raise RuntimeError("Safe-control lease did not return to the disabled state.")
    if not quiet:
        print("Safe-control canary disabled; control gates returned to service defaults.")


def enable(
    profile_id: str, *, operator_control: bool = False, lease_seconds: int = DEFAULT_LEASE_SECONDS
) -> None:
    _require_root()
    lease_seconds = _bounded_lease_seconds(lease_seconds)
    _run("systemctl", "is-active", "--quiet", SERVICE)
    _validate_closed_policy()
    _validate_no_conflicting_artifacts()
    if operator_control:
        _validate_no_external_operator_control_config()
    plan = _profile_plan(profile_id)
    session = _validate_pre_activation(plan)
    executor = _executor(session["adapter_id"])
    token = secrets.token_urlsafe(48)
    CRED_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(CRED_DIR, 0o700)
    DROPIN_DIR.mkdir(parents=True, exist_ok=True, mode=0o755)
    os.chmod(DROPIN_DIR, 0o755)
    armed_at = time.time()
    lease_expires_at = armed_at + lease_seconds
    try:
        _atomic_write(TOKEN_FILE, token, 0o600)
        _write_manifest(
            plan, operator_control=operator_control, lease_seconds=lease_seconds,
            armed_at=armed_at,
        )
        operator_profile = profile_id if operator_control else None
        _atomic_write(
            DROPIN_FILE,
            _dropin_text(
                session, executor, operator_profile=operator_profile,
                lease_seconds=lease_seconds, lease_expires_at=lease_expires_at,
            ),
            0o644,
        )
        _restart()
        _validate_post_activation(profile_id, session, operator_control=operator_control)
        _schedule_expiry(lease_seconds)
    except Exception:
        disable(quiet=True)
        raise
    print(f"Safe-control profile ARMED but not executed: {profile_id}")
    print(f"Device: {session['device_name']} / {session['device_id']}")
    print(f"Operation: {session['operation']}")
    print(f"Baseline: {session['baseline_parameters']} -> Target: {session['target_parameters']}")
    print(f"Baseline state: {session.get('baseline_state') or {}}")
    print(f"Recovery commands: {session.get('recovery_commands') or []}")
    print("Operator dashboard broker: " + ("ARMED for this profile" if operator_control else "closed"))
    print(f"Auto-disable lease: {lease_seconds} seconds")


def status() -> None:
    policy = _api("/control-policy")
    summary = {"policy": policy, "armed": DROPIN_FILE.exists()}
    if os.geteuid() == 0 and MANIFEST_FILE.exists():
        manifest = load_manifest()
        summary["profile_id"] = manifest["profile"].get("profile_id")
        summary["session"] = manifest["session"]
    print(json.dumps(summary, indent=2))


def _parse_enable_args(args: list[str]) -> tuple[str, bool, int]:
    operator_control = False
    lease_seconds = DEFAULT_LEASE_SECONDS
    profile_id: str | None = None
    index = 0
    while index < len(args):
        value = args[index]
        if value == "--operator":
            if operator_control:
                raise SystemExit("--operator may be specified only once.")
            operator_control = True
            index += 1
            continue
        if value == "--ttl":
            if index + 1 >= len(args):
                raise SystemExit("--ttl requires a lease in seconds.")
            try:
                lease_seconds = _bounded_lease_seconds(args[index + 1])
            except RuntimeError as exc:
                raise SystemExit(str(exc)) from exc
            index += 2
            continue
        if value.startswith("--") or profile_id is not None:
            raise SystemExit("usage: safe_control_canary.py enable <registered-profile-id> [--operator] [--ttl seconds]")
        profile_id = value
        index += 1
    if not profile_id:
        raise SystemExit("usage: safe_control_canary.py enable <registered-profile-id> [--operator] [--ttl seconds]")
    return profile_id, operator_control, lease_seconds


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    if action == "enable":
        profile_id, operator_control, lease_seconds = _parse_enable_args(sys.argv[2:])
        enable(
            profile_id, operator_control=operator_control, lease_seconds=lease_seconds
        )
    elif action == "disable":
        args = sys.argv[2:]
        if args not in ([], ["--expired"]):
            raise SystemExit("usage: safe_control_canary.py disable")
        disable(cancel_timer=args != ["--expired"])
    elif action == "status":
        status()
    else:
        raise SystemExit(
            "usage: safe_control_canary.py [status|disable|enable <registered-profile-id> [--operator] [--ttl seconds]]"
        )


if __name__ == "__main__":
    main()
