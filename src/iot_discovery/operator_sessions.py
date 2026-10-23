from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from pydantic import BaseModel

COOKIE_NAME = "iot_operator_session"
CSRF_HEADER = "X-IOT-Operator-CSRF"
DEFAULT_PAIRING_FILE = Path("/run/iot-discovery/operator_pairing.json")


class OperatorSessionPolicy(BaseModel):
    enabled: bool
    ttl_seconds: int
    pairing_ttl_seconds: int
    secure_transport_required: bool = True
    local_panel_persistence_enabled: bool = False
    local_panel_ttl_seconds: int = 2592000


class IssuedOperatorSession(BaseModel):
    cookie_value: str
    csrf_token: str
    expires_at: str
    ttl_seconds: int


class OperatorSessionStatus(BaseModel):
    authenticated: bool
    expires_at: str | None = None
    csrf_required: bool = True
    reason: str


class OperatorSessionError(RuntimeError):
    def __init__(self, message: str, status_code: int = 403) -> None:
        super().__init__(message)
        self.status_code = status_code


def _bounded_int(name: str, default: int, low: int, high: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = default
    return max(low, min(high, value))


def current_operator_session_policy() -> OperatorSessionPolicy:
    return OperatorSessionPolicy(
        enabled=os.environ.get("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "0") == "1",
        ttl_seconds=_bounded_int("IOT_DISCOVERY_OPERATOR_SESSION_TTL", 900, 60, 3600),
        pairing_ttl_seconds=_bounded_int("IOT_DISCOVERY_OPERATOR_PAIRING_TTL", 120, 30, 600),
        local_panel_persistence_enabled=(
            os.environ.get("IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_PERSIST", "0") == "1"
        ),
        local_panel_ttl_seconds=_bounded_int(
            "IOT_DISCOVERY_OPERATOR_LOCAL_PANEL_TTL", 2592000, 3600, 7776000
        ),
    )


def pairing_file_path() -> Path:
    value = os.environ.get("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", "").strip()
    return Path(value) if value else DEFAULT_PAIRING_FILE



def operator_session_store_path() -> Path:
    value = os.environ.get("IOT_DISCOVERY_OPERATOR_SESSION_STORE", "").strip()
    if value:
        return Path(value)
    data_dir = Path(os.environ.get("IOT_DISCOVERY_DATA_DIR", "data"))
    return data_dir / "operator_sessions.json"


def loopback_client(client_host: str | None) -> bool:
    return (client_host or "").strip().lower() in {"127.0.0.1", "::1", "localhost"}

def secure_context(scheme: str, client_host: str | None) -> bool:
    host = (client_host or "").strip().lower()
    return scheme.lower() == "https" or host in {"127.0.0.1", "::1", "localhost"}


def token_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def iso_timestamp(epoch_seconds: float) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).isoformat().replace("+00:00", "Z")


class OperatorSessionManager:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._records: dict[str, dict[str, object]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _binding(client_host: str | None, user_agent: str | None) -> str:
        material = f"{client_host or ''}\0{user_agent or ''}"
        return token_digest(material)

    def clear_memory(self) -> None:
        with self._lock:
            self._records.clear()

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
            try:
                operator_session_store_path().unlink(missing_ok=True)
            except OSError:
                pass

    def _persist_locked(self, now: float | None = None) -> None:
        policy = current_operator_session_policy()
        path = operator_session_store_path()
        if not policy.local_panel_persistence_enabled:
            return
        current = self._clock() if now is None else now
        records = {
            digest: record
            for digest, record in self._records.items()
            if bool(record.get("persistent"))
            and float(record.get("expires_at") or 0) > current
        }
        if not records:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "records": records}
        temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            os.chmod(path, 0o600)
        except Exception:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def restore_persistent(self) -> int:
        with self._lock:
            self._records.clear()
            policy = current_operator_session_policy()
            if not policy.enabled or not policy.local_panel_persistence_enabled:
                return 0
            path = operator_session_store_path()
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return 0
            except (OSError, UnicodeError, json.JSONDecodeError):
                return 0
            if payload.get("version") != 1 or not isinstance(payload.get("records"), dict):
                return 0
            now = self._clock()
            restored = 0
            for digest, record in payload["records"].items():
                if not isinstance(digest, str) or not isinstance(record, dict):
                    continue
                try:
                    expires_at = float(record.get("expires_at") or 0)
                except (TypeError, ValueError):
                    continue
                csrf_token = str(record.get("csrf_token") or "")
                csrf_digest = str(record.get("csrf_digest") or "")
                binding = str(record.get("binding") or "")
                if (
                    expires_at <= now
                    or not bool(record.get("persistent"))
                    or not csrf_token
                    or not csrf_digest
                    or not binding
                    or not hmac.compare_digest(token_digest(csrf_token), csrf_digest)
                ):
                    continue
                self._records[digest] = {
                    "expires_at": expires_at,
                    "binding": binding,
                    "csrf_digest": csrf_digest,
                    "csrf_token": csrf_token,
                    "persistent": True,
                }
                restored += 1
            try:
                self._persist_locked(now)
            except OSError:
                pass
            return restored

    def _require_enabled_and_secure(self, scheme: str, client_host: str | None) -> OperatorSessionPolicy:
        policy = current_operator_session_policy()
        if not policy.enabled:
            raise OperatorSessionError("Operator sessions are disabled.", status_code=503)
        if policy.secure_transport_required and not secure_context(scheme, client_host):
            raise OperatorSessionError(
                "Operator pairing requires HTTPS for non-loopback clients.", status_code=403
            )
        return policy

    def consume_pairing_token(
        self,
        token: str,
        *,
        scheme: str,
        client_host: str | None,
        user_agent: str | None,
    ) -> IssuedOperatorSession:
        policy = self._require_enabled_and_secure(scheme, client_host)
        candidate = token.strip().replace(" ", "")
        if len(candidate) != 6 or not candidate.isascii() or not candidate.isdigit():
            raise OperatorSessionError("Operator pairing failed.")
        path = pairing_file_path()
        with self._lock:
            now = self._clock()
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                raise OperatorSessionError("Operator pairing failed.") from None
            expected = str(payload.get("token_digest") or "")
            try:
                expires_at = float(payload.get("expires_at") or 0)
            except (TypeError, ValueError):
                raise OperatorSessionError("Operator pairing failed.") from None
            if expires_at <= now:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise OperatorSessionError("Operator pairing failed.")
            if not expected or not hmac.compare_digest(token_digest(candidate), expected):
                raise OperatorSessionError("Operator pairing failed.")
            try:
                path.unlink()
            except OSError as exc:
                raise OperatorSessionError("Operator pairing ticket could not be consumed.", 500) from exc

            cookie_value = secrets.token_urlsafe(32)
            csrf_token = secrets.token_urlsafe(24)
            persistent = (
                policy.local_panel_persistence_enabled and loopback_client(client_host)
            )
            ttl_seconds = (
                policy.local_panel_ttl_seconds if persistent else policy.ttl_seconds
            )
            session_expires = now + ttl_seconds
            digest = token_digest(cookie_value)
            self._records[digest] = {
                "expires_at": session_expires,
                "binding": self._binding(client_host, user_agent),
                "csrf_digest": token_digest(csrf_token),
                "csrf_token": csrf_token,
                "persistent": persistent,
            }
            if persistent:
                try:
                    self._persist_locked(now)
                except OSError as exc:
                    self._records.pop(digest, None)
                    raise OperatorSessionError(
                        "Trusted local panel enrollment could not be persisted.", 500
                    ) from exc
            return IssuedOperatorSession(
                cookie_value=cookie_value,
                csrf_token=csrf_token,
                expires_at=iso_timestamp(session_expires),
                ttl_seconds=ttl_seconds,
            )

    def verify(
        self,
        cookie_value: str | None,
        *,
        scheme: str,
        client_host: str | None,
        user_agent: str | None,
        csrf_token: str | None = None,
        require_csrf: bool = False,
    ) -> OperatorSessionStatus:
        try:
            self._require_enabled_and_secure(scheme, client_host)
        except OperatorSessionError as exc:
            return OperatorSessionStatus(authenticated=False, reason=str(exc))
        if not cookie_value:
            return OperatorSessionStatus(authenticated=False, reason="Operator session cookie is missing.")
        digest = token_digest(cookie_value)
        with self._lock:
            record = self._records.get(digest)
            if record is None:
                return OperatorSessionStatus(authenticated=False, reason="Operator session is not valid.")
            now = self._clock()
            expires_at = float(record["expires_at"])
            if expires_at <= now:
                persistent = bool(record.get("persistent"))
                self._records.pop(digest, None)
                if persistent:
                    try:
                        self._persist_locked(now)
                    except OSError:
                        pass
                return OperatorSessionStatus(authenticated=False, reason="Operator session has expired.")
            if not hmac.compare_digest(
                str(record["binding"]), self._binding(client_host, user_agent)
            ):
                return OperatorSessionStatus(authenticated=False, reason="Operator session client binding does not match.")
            if require_csrf:
                if not csrf_token or not hmac.compare_digest(
                    str(record["csrf_digest"]), token_digest(csrf_token)
                ):
                    return OperatorSessionStatus(authenticated=False, reason="Operator CSRF token is not valid.")
            return OperatorSessionStatus(
                authenticated=True,
                expires_at=iso_timestamp(expires_at),
                reason="Operator session accepted.",
            )

    def csrf_for_session(self, cookie_value: str | None, *, scheme: str, client_host: str | None, user_agent: str | None) -> str | None:
        status = self.verify(cookie_value, scheme=scheme, client_host=client_host, user_agent=user_agent)
        if not status.authenticated or not cookie_value:
            return None
        with self._lock:
            record = self._records.get(token_digest(cookie_value))
            if record is None:
                return None
            value = record.get("csrf_token")
            return str(value) if value else None

    def revoke(self, cookie_value: str | None) -> None:
        if not cookie_value:
            return
        with self._lock:
            record = self._records.pop(token_digest(cookie_value), None)
            if record and bool(record.get("persistent")):
                try:
                    self._persist_locked()
                except OSError:
                    pass
