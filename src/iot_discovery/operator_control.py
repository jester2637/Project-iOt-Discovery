from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from .auth import authorize
from .control_authorization import ControlAuthorization
from .control_policy import current_control_policy
from .control_sessions import SafeControlProfile, SafeControlSession, safe_control_profile


class OperatorControlPolicy(BaseModel):
    enabled: bool = False
    allowed_profiles: set[str] = Field(default_factory=set)
    explicit_profile_scope_required: bool = True
    reason: str


class OperatorControlLease(BaseModel):
    configured: bool = False
    active: bool = False
    ttl_seconds: int | None = None
    expires_at: str | None = None
    remaining_seconds: int = 0
    reason: str


OPERATOR_CONFIRMATION_HEADER = "X-IOT-Operator-Confirmation"


def operator_confirmation_ttl_seconds() -> int:
    raw = os.environ.get("IOT_DISCOVERY_OPERATOR_CONFIRMATION_TTL", "").strip()
    try:
        value = int(raw) if raw else 30
    except ValueError:
        value = 30
    return max(10, min(120, value))


class OperatorControlDecision(BaseModel):
    profile_id: str
    allowed: bool = False
    broker_enabled: bool = False
    profile_registered: bool = False
    profile_allowed: bool = False
    control_token_configured: bool = False
    global_control_enabled: bool = False
    device_scope_allowed: bool = False
    adapter_scope_allowed: bool = False
    operation_scope_allowed: bool = False
    lease_configured: bool = False
    lease_active: bool = False
    lease_expires_at: str | None = None
    lease_remaining_seconds: int = 0
    reasons: list[str] = Field(default_factory=list)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def safe_control_session_fingerprint(session: SafeControlSession) -> str:
    payload = session.model_dump(mode="json")
    payload.pop("created_at", None)
    payload["allowed_operations"] = sorted(payload.get("allowed_operations") or [])
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return _digest(canonical)


def _iso_timestamp(epoch_seconds: float) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def current_operator_control_lease(clock=time.time) -> OperatorControlLease:
    raw_expiry = os.environ.get("IOT_DISCOVERY_CONTROL_LEASE_EXPIRES_AT", "").strip()
    raw_ttl = os.environ.get("IOT_DISCOVERY_CONTROL_LEASE_TTL_SECONDS", "").strip()
    if not raw_expiry:
        return OperatorControlLease(reason="No active safe-control lease is configured.")
    try:
        expiry = float(raw_expiry)
    except ValueError:
        return OperatorControlLease(configured=True, reason="Safe-control lease expiry is invalid.")
    try:
        ttl = int(raw_ttl) if raw_ttl else None
    except ValueError:
        ttl = None
    now = float(clock())
    remaining = max(0, int(expiry - now + 0.999))
    active = expiry > now
    reason = "Safe-control lease is active." if active else "Safe-control lease has expired."
    return OperatorControlLease(
        configured=True, active=active, ttl_seconds=ttl,
        expires_at=_iso_timestamp(expiry), remaining_seconds=remaining,
        reason=reason,
    )


class OperatorControlConfirmationStore:
    def __init__(self, clock=time.time) -> None:
        self._clock = clock
        self._records: dict[str, dict[str, object]] = {}
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._records.clear()

    def active_count(self) -> int:
        now = self._clock()
        with self._lock:
            expired = [key for key, row in self._records.items() if float(row["expires_at"]) <= now]
            for key in expired:
                self._records.pop(key, None)
            return len(self._records)

    def issue(self, profile_id: str, operator_cookie: str, session: SafeControlSession) -> dict[str, object]:
        if not operator_cookie:
            raise PermissionError("Operator session cookie is required for confirmation.")
        token = secrets.token_urlsafe(24)
        now = self._clock()
        expires_at = now + operator_confirmation_ttl_seconds()
        with self._lock:
            self._records[_digest(token)] = {
                "profile_id": profile_id,
                "operator_binding": _digest(operator_cookie),
                "session_fingerprint": safe_control_session_fingerprint(session),
                "expires_at": expires_at,
            }
        return {
            "confirmation": token,
            "expires_at": _iso_timestamp(expires_at),
            "single_use": True,
        }

    def consume(self, confirmation: str | None, profile_id: str, operator_cookie: str | None) -> str:
        if not confirmation or not operator_cookie:
            raise PermissionError("A prepared operator confirmation is required.")
        with self._lock:
            record = self._records.pop(_digest(confirmation), None)
        if record is None:
            raise PermissionError("Operator confirmation is not valid or was already used.")
        if float(record["expires_at"]) <= self._clock():
            raise PermissionError("Operator confirmation has expired.")
        if not hmac.compare_digest(str(record["profile_id"]), profile_id):
            raise PermissionError("Operator confirmation profile does not match.")
        if not hmac.compare_digest(str(record["operator_binding"]), _digest(operator_cookie)):
            raise PermissionError("Operator confirmation session binding does not match.")
        return str(record["session_fingerprint"])


def _csv_env(name: str) -> set[str]:
    return {item.strip() for item in os.environ.get(name, "").split(",") if item.strip()}


def current_operator_control_policy() -> OperatorControlPolicy:
    enabled = os.environ.get("IOT_DISCOVERY_OPERATOR_CONTROL_ENABLED", "0") == "1"
    allowed_profiles = _csv_env("IOT_DISCOVERY_OPERATOR_CONTROL_PROFILES")
    if not enabled:
        reason = "Operator physical control is disabled by default."
    elif not allowed_profiles:
        reason = "Operator physical control is enabled, but no safe-control profiles are allowed."
    else:
        reason = "Operator physical control is enabled for explicitly allowed safe-control profiles."
    return OperatorControlPolicy(
        enabled=enabled,
        allowed_profiles=allowed_profiles,
        reason=reason,
    )


def evaluate_operator_control_authorization(
    profile_id: str, *, require_active_lease: bool = True
) -> OperatorControlDecision:
    broker = current_operator_control_policy()
    control = current_control_policy()
    lease = current_operator_control_lease()
    control_auth = authorize("control", None)
    reasons: list[str] = []
    try:
        profile = safe_control_profile(profile_id)
        registered = True
    except KeyError:
        profile = None
        registered = False
        reasons.append("Safe-control profile is not registered.")

    profile_allowed = profile_id in broker.allowed_profiles
    if not broker.enabled:
        reasons.append(broker.reason)
    elif not profile_allowed:
        reasons.append(f"Safe-control profile is not enabled for operator control: {profile_id}")
    if not control_auth.configured:
        reasons.append(control_auth.reason)
    if not control.enabled:
        reasons.append(control.reason)
    if require_active_lease and broker.enabled and not lease.active:
        reasons.append(lease.reason)

    device_allowed = bool(profile and profile.device_id in control.allowed_devices)
    adapter_allowed = bool(profile and profile.adapter_id in control.allowed_adapters)
    operation_allowed = bool(profile and profile.operation in control.allowed_operations)
    if profile and control.enabled and not device_allowed:
        reasons.append(f"Device is not explicitly enabled for writes: {profile.device_id}")
    if profile and control.enabled and not adapter_allowed:
        reasons.append(f"Adapter is not explicitly enabled for writes: {profile.adapter_id}")
    if profile and control.enabled and not operation_allowed:
        reasons.append(f"Operation is not explicitly enabled for writes: {profile.operation}")

    allowed = bool(
        broker.enabled
        and registered
        and profile_allowed
        and control_auth.configured
        and control.enabled
        and device_allowed
        and adapter_allowed
        and operation_allowed
        and (lease.active or not require_active_lease)
    )
    return OperatorControlDecision(
        profile_id=profile_id,
        allowed=allowed,
        broker_enabled=broker.enabled,
        profile_registered=registered,
        profile_allowed=profile_allowed,
        control_token_configured=control_auth.configured,
        global_control_enabled=control.enabled,
        device_scope_allowed=device_allowed,
        adapter_scope_allowed=adapter_allowed,
        operation_scope_allowed=operation_allowed,
        lease_configured=lease.configured,
        lease_active=lease.active,
        lease_expires_at=lease.expires_at,
        lease_remaining_seconds=lease.remaining_seconds,
        reasons=reasons,
    )


def broker_control_authorization(
    profile: SafeControlProfile,
    operation: str,
    *,
    require_active_lease: bool = True,
) -> ControlAuthorization:
    decision = evaluate_operator_control_authorization(
        profile.profile_id, require_active_lease=require_active_lease
    )
    control = current_control_policy()
    operation_allowed = operation in control.allowed_operations
    if not decision.allowed or not operation_allowed:
        reasons = list(decision.reasons)
        if not operation_allowed:
            reasons.append(f"Operation is not explicitly enabled for writes: {operation}")
        raise PermissionError("; ".join(reasons) or "Operator control authorization denied.")
    return ControlAuthorization(
        device_id=profile.device_id,
        adapter_id=profile.adapter_id,
        operation=operation,
        allowed=True,
        token_configured=True,
        token_valid=True,
        policy_enabled=True,
        device_allowed=True,
        adapter_allowed=True,
        operation_allowed=True,
        reasons=["Server-side operator broker authorization accepted."],
    )
