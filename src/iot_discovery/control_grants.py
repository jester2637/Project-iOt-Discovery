from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .control_authorization import ControlAuthorization, require_control_authorization
from .control_policy import current_control_policy


def control_grant_ttl_seconds() -> float:
    raw = float(os.environ.get("IOT_DISCOVERY_CONTROL_GRANT_TTL_SECONDS", "60"))
    return min(300.0, max(5.0, raw))


def _intent_digest(
    device_id: str,
    adapter_id: str,
    operation: str,
    parameters: dict[str, Any],
) -> str:
    payload = {
        "device_id": device_id,
        "adapter_id": adapter_id,
        "operation": operation,
        "parameters": parameters,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class _GrantRecord:
    device_id: str
    adapter_id: str
    operation: str
    intent_digest: str
    expires_at: float
    authority_source: str = "control_token"
    token_configured: bool = True
    operator_session_verified: bool = False


class ControlGrantStore:
    def __init__(self, *, max_active: int = 1024) -> None:
        self._max_active = max_active
        self._records: dict[str, _GrantRecord] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _token_digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def _prune_locked(self, now: float) -> None:
        expired = [key for key, value in self._records.items() if value.expires_at <= now]
        for key in expired:
            self._records.pop(key, None)

    def issue(
        self,
        device_id: str,
        adapter_id: str,
        operation: str,
        parameters: dict[str, Any],
        *,
        authorization: ControlAuthorization,
        ttl_seconds: float | None = None,
    ) -> dict[str, Any]:
        if (
            authorization.device_id != device_id
            or authorization.adapter_id != adapter_id
            or authorization.operation != operation
        ):
            raise PermissionError("Control authorization does not match grant intent.")
        require_control_authorization(authorization)
        ttl = control_grant_ttl_seconds() if ttl_seconds is None else ttl_seconds
        now = time.time()
        expires_at = now + ttl
        token = secrets.token_urlsafe(32)
        token_digest = self._token_digest(token)
        record = _GrantRecord(
            device_id=device_id,
            adapter_id=adapter_id,
            operation=operation,
            intent_digest=_intent_digest(device_id, adapter_id, operation, parameters),
            expires_at=expires_at,
            authority_source=authorization.authority_source,
            token_configured=authorization.token_configured,
            operator_session_verified=authorization.operator_session_verified,
        )
        with self._lock:
            self._prune_locked(now)
            if len(self._records) >= self._max_active:
                raise RuntimeError("Too many active control grants.")
            self._records[token_digest] = record
        return {
            "grant": token,
            "device_id": device_id,
            "adapter_id": adapter_id,
            "operation": operation,
            "parameters": parameters,
            "expires_at": (
                datetime.fromtimestamp(expires_at, timezone.utc)
                .isoformat()
                .replace("+00:00", "Z")
            ),
            "ttl_seconds": ttl,
            "single_use": True,
        }

    def consume(
        self,
        token: str | None,
        device_id: str,
        adapter_id: str,
        operation: str,
        parameters: dict[str, Any],
    ) -> ControlAuthorization:
        if not token:
            raise PermissionError("A valid single-use control grant is required.")
        token_digest = self._token_digest(token)
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            record = self._records.pop(token_digest, None)
        if record is None:
            raise PermissionError("Control grant is invalid, expired, or already used.")
        expected = _intent_digest(device_id, adapter_id, operation, parameters)
        if record.intent_digest != expected:
            raise PermissionError("Control grant does not match this command intent.")
        policy = current_control_policy()
        device_allowed = device_id in policy.allowed_devices
        adapter_allowed = adapter_id in policy.allowed_adapters
        operation_allowed = operation in policy.allowed_operations
        if not (
            policy.enabled
            and device_allowed
            and adapter_allowed
            and operation_allowed
        ):
            raise PermissionError("Control policy no longer authorizes this grant.")
        # The consumed authorization keeps the authority the grant was issued under, so an
        # operator-session grant can never be upgraded into a "valid control token" one.
        from_operator_session = record.authority_source == "operator_session"
        return ControlAuthorization(
            device_id=device_id,
            adapter_id=adapter_id,
            operation=operation,
            allowed=True,
            token_configured=record.token_configured,
            token_valid=not from_operator_session,
            policy_enabled=True,
            device_allowed=True,
            adapter_allowed=True,
            operation_allowed=True,
            authority_source=record.authority_source,
            operator_session_verified=record.operator_session_verified,
            reasons=[
                "Single-use intent-bound operator-session grant accepted."
                if from_operator_session else
                "Single-use intent-bound control grant accepted."
            ],
        )

    def active_count(self) -> int:
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            return len(self._records)

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
