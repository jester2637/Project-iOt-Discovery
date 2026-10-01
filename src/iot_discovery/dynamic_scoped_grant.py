from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from .dynamic_grant_bridge import grant_intent_digest
from .dynamic_scoped_session import (
    CurrentDynamicScopedSessionState,
    DynamicScopedSessionEvent,
    ScopedCommandPurpose,
)


ScopedGrantAction = Literal["grant_issued", "grant_revoked"]


class DynamicScopedGrantEvent(BaseModel):
    event_id: int | None = None
    recorded_at: str
    profile_id: str
    action: ScopedGrantAction
    scoped_session_event_id: int
    scoped_session_evidence_fingerprint: str
    handoff_event_id: int
    grant_bridge_event_id: int
    authority_eligibility_event_id: int
    registration_evidence_fingerprint: str
    activation_event_id: int
    link_event_id: int
    transition_event_id: int
    session_fingerprint: str
    device_id: str
    adapter_id: str
    command_purpose: ScopedCommandPurpose
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    intent_digest: str
    token_digest: str
    expires_at: str
    evidence_fingerprint: str
    actor: Literal["operator"] = "operator"
    note: str | None = None
    grant_issued: bool = False
    target_only_issuance: bool = True
    single_use: bool = True
    raw_token_persisted: bool = False
    restart_invalidates_token: bool = True
    generic_control_policy_reuse_allowed: bool = False
    runtime_quarantine_enforced: bool = True
    runtime_link_preservation_supported: bool = False
    execution_supported: bool = False
    execution_authority_available: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class CurrentDynamicScopedGrantState(BaseModel):
    profile_id: str
    event_id: int | None = None
    scoped_session_event_id: int | None = None
    current_scoped_session_event_id: int | None = None
    session_binding_current: bool = False
    token_live_in_process: bool = False
    unexpired: bool = False
    expires_at: str | None = None
    grant_active: bool = False
    target_only_issuance: bool = True
    single_use: bool = True
    raw_token_persisted: bool = False
    restart_invalidates_token: bool = True
    generic_control_policy_reuse_allowed: bool = False
    runtime_quarantine_enforced: bool = True
    runtime_link_preservation_supported: bool = False
    execution_supported: bool = False
    execution_authority_available: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicScopedGrantLedgerView(BaseModel):
    event_count: int = 0
    active_grant_count: int = 0
    events: list[DynamicScopedGrantEvent] = Field(default_factory=list)
    append_only: bool = True
    target_only_issuance: bool = True
    single_use: bool = True
    raw_token_persisted: bool = False
    restart_invalidates_token: bool = True
    generic_control_policy_reuse_allowed: bool = False
    runtime_quarantine_enforced: bool = True
    runtime_link_preservation_supported: bool = False
    execution_supported: bool = False
    execution_authority_available: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicScopedGrantAdmission(BaseModel):
    profile_id: str
    scoped_session_event_id: int | None = None
    requested_operation: str
    requested_parameters: dict[str, Any] = Field(default_factory=dict)
    requested_intent_digest: str
    command_purpose: ScopedCommandPurpose | None = None
    session_current: bool = False
    exact_command_match: bool = False
    target_command: bool = False
    issuance_ready: bool = False
    blockers: list[str] = Field(default_factory=list)
    read_only_assessment: bool = True
    target_only_issuance: bool = True
    execution_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


def _parse_iso(value: str) -> datetime:
    rendered = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(rendered)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(epoch_seconds: float) -> str:
    return datetime.fromtimestamp(epoch_seconds, timezone.utc).isoformat().replace("+00:00", "Z")


def scoped_grant_ttl_seconds() -> float:
    # Deliberately short and always narrower than the parent v18 session window.
    return 30.0


def scoped_grant_evidence_fingerprint(
    session_event: DynamicScopedSessionEvent,
    *,
    intent_digest: str,
    token_digest: str,
    expires_at: str,
) -> str:
    canonical = {
        "profile_id": session_event.profile_id,
        "scoped_session_event_id": session_event.event_id,
        "scoped_session_evidence_fingerprint": session_event.evidence_fingerprint,
        "session_fingerprint": session_event.session_fingerprint,
        "handoff_event_id": session_event.handoff_event_id,
        "grant_bridge_event_id": session_event.grant_bridge_event_id,
        "authority_eligibility_event_id": session_event.authority_eligibility_event_id,
        "activation_event_id": session_event.activation_event_id,
        "link_event_id": session_event.link_event_id,
        "transition_event_id": session_event.transition_event_id,
        "intent_digest": intent_digest,
        "token_digest": token_digest,
        "expires_at": expires_at,
        "target_only_issuance": True,
        "single_use": True,
        "runtime_quarantine_enforced": True,
    }
    rendered = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def evaluate_dynamic_scoped_grant_admission(
    session_event: DynamicScopedSessionEvent,
    session_state: CurrentDynamicScopedSessionState | None,
    *,
    operation: str,
    parameters: dict[str, Any],
) -> DynamicScopedGrantAdmission:
    requested_digest = grant_intent_digest(
        session_event.device_id,
        session_event.adapter_id,
        operation,
        parameters,
    )
    current = bool(
        session_state is not None
        and session_state.event_id == session_event.event_id
        and session_state.session_authorized
        and session_state.handoff_binding_current
        and session_state.session_binding_current
        and session_state.unexpired
    )
    matched = next(
        (
            item
            for item in session_event.commands
            if item.operation == operation
            and item.parameters == parameters
            and item.intent_digest == requested_digest
        ),
        None,
    )
    blockers: list[str] = []
    if not current:
        blockers.append("Scoped session is not current and authorized.")
    if matched is None:
        blockers.append("Requested command intent is not sealed into the scoped session.")
    elif matched.purpose != "target":
        blockers.append("v19 grant issuance is target-only; recovery requires later execution evidence.")
    return DynamicScopedGrantAdmission(
        profile_id=session_event.profile_id,
        scoped_session_event_id=session_event.event_id,
        requested_operation=operation,
        requested_parameters=dict(parameters),
        requested_intent_digest=requested_digest,
        command_purpose=matched.purpose if matched else None,
        session_current=current,
        exact_command_match=matched is not None,
        target_command=bool(matched and matched.purpose == "target"),
        issuance_ready=bool(current and matched is not None and matched.purpose == "target" and not blockers),
        blockers=blockers,
    )


def build_dynamic_scoped_grant_event(
    session_event: DynamicScopedSessionEvent,
    session_state: CurrentDynamicScopedSessionState | None,
    *,
    action: ScopedGrantAction,
    recorded_at: str,
    token_digest: str,
    operation: str,
    parameters: dict[str, Any],
    prior_event: DynamicScopedGrantEvent | None = None,
    note: str | None = None,
) -> DynamicScopedGrantEvent:
    if session_event.event_id is None:
        raise ValueError("Scoped grant issuance requires persisted v18 session evidence.")
    if prior_event is not None and prior_event.profile_id != session_event.profile_id:
        raise ValueError("Prior scoped-grant metadata belongs to a different profile.")
    if len(token_digest) != 64 or any(ch not in "0123456789abcdef" for ch in token_digest):
        raise ValueError("Scoped grant token digest must be a lowercase SHA-256 digest.")

    recorded_time = _parse_iso(recorded_at)
    if action == "grant_issued":
        admission = evaluate_dynamic_scoped_grant_admission(
            session_event,
            session_state,
            operation=operation,
            parameters=parameters,
        )
        if not admission.issuance_ready:
            raise ValueError("Scoped grant issuance denied: " + "; ".join(admission.blockers))
        if not session_event.runtime_quarantine_enforced:
            raise ValueError("Runtime quarantine must remain enforced during scoped grant issuance.")
        if session_event.execution_supported or session_event.control_authority_granted:
            raise ValueError("v18 session evidence unexpectedly carries execution authority.")
        if session_event.device_mutation_performed:
            raise ValueError("v18 session evidence already carries prohibited device mutation.")
        parent_expiry = _parse_iso(session_event.expires_at)
        if parent_expiry <= recorded_time:
            raise ValueError("Scoped session expired before grant issuance.")
        expires_epoch = min(
            parent_expiry.timestamp(),
            recorded_time.timestamp() + scoped_grant_ttl_seconds(),
        )
        expires_at = _iso(expires_epoch)
        matched = next(
            item
            for item in session_event.commands
            if item.operation == operation
            and item.parameters == parameters
            and item.intent_digest == admission.requested_intent_digest
        )
        if matched.purpose != "target":
            raise ValueError("v19 scoped grants may only be issued for target commands.")
        if prior_event is not None and prior_event.grant_issued:
            try:
                if _parse_iso(prior_event.expires_at) > recorded_time:
                    raise ValueError("A prior scoped grant remains unexpired; revoke or let it expire first.")
            except ValueError as exc:
                if str(exc).startswith("A prior scoped grant remains"):
                    raise
        command_purpose: ScopedCommandPurpose = matched.purpose
        intent_digest = matched.intent_digest
    else:
        if prior_event is None or not prior_event.grant_issued:
            raise ValueError("No issued scoped grant exists to revoke.")
        if prior_event.scoped_session_event_id != session_event.event_id:
            raise ValueError("Scoped-grant revoke must use its originally bound v18 session evidence.")
        operation = prior_event.operation
        parameters = dict(prior_event.parameters)
        command_purpose = prior_event.command_purpose
        intent_digest = prior_event.intent_digest
        token_digest = prior_event.token_digest
        expires_at = prior_event.expires_at

    evidence = scoped_grant_evidence_fingerprint(
        session_event,
        intent_digest=intent_digest,
        token_digest=token_digest,
        expires_at=expires_at,
    )
    return DynamicScopedGrantEvent(
        recorded_at=recorded_at,
        profile_id=session_event.profile_id,
        action=action,
        scoped_session_event_id=int(session_event.event_id),
        scoped_session_evidence_fingerprint=session_event.evidence_fingerprint,
        handoff_event_id=session_event.handoff_event_id,
        grant_bridge_event_id=session_event.grant_bridge_event_id,
        authority_eligibility_event_id=session_event.authority_eligibility_event_id,
        registration_evidence_fingerprint=session_event.registration_evidence_fingerprint,
        activation_event_id=session_event.activation_event_id,
        link_event_id=session_event.link_event_id,
        transition_event_id=session_event.transition_event_id,
        session_fingerprint=session_event.session_fingerprint,
        device_id=session_event.device_id,
        adapter_id=session_event.adapter_id,
        command_purpose=command_purpose,
        operation=operation,
        parameters=dict(parameters),
        intent_digest=intent_digest,
        token_digest=token_digest,
        expires_at=expires_at,
        evidence_fingerprint=evidence,
        note=note,
        grant_issued=(action == "grant_issued"),
    )


@dataclass(frozen=True)
class _LiveScopedGrant:
    profile_id: str
    scoped_session_event_id: int
    intent_digest: str
    expires_at_epoch: float


class DynamicScopedGrantTokenStore:
    """Memory-only single-use token material. Restart intentionally invalidates all grants."""

    def __init__(self, *, max_active: int = 128, clock=time.time) -> None:
        self._max_active = max_active
        self._clock = clock
        self._records: dict[str, _LiveScopedGrant] = {}
        self._lock = threading.Lock()

    @staticmethod
    def digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _prune_locked(self, now: float) -> None:
        expired = [key for key, row in self._records.items() if row.expires_at_epoch <= now]
        for key in expired:
            self._records.pop(key, None)

    def issue(
        self,
        *,
        profile_id: str,
        scoped_session_event_id: int,
        intent_digest: str,
        expires_at: str,
    ) -> tuple[str, str]:
        now = float(self._clock())
        expiry = _parse_iso(expires_at).timestamp()
        if expiry <= now:
            raise PermissionError("Scoped grant expiry is not in the future.")
        token = secrets.token_urlsafe(32)
        token_digest = self.digest(token)
        with self._lock:
            self._prune_locked(now)
            if len(self._records) >= self._max_active:
                raise RuntimeError("Too many active dynamic scoped grants.")
            self._records[token_digest] = _LiveScopedGrant(
                profile_id=profile_id,
                scoped_session_event_id=int(scoped_session_event_id),
                intent_digest=intent_digest,
                expires_at_epoch=expiry,
            )
        return token, token_digest

    def revoke_digest(self, token_digest: str) -> bool:
        with self._lock:
            return self._records.pop(token_digest, None) is not None

    def live_digests(self) -> set[str]:
        now = float(self._clock())
        with self._lock:
            self._prune_locked(now)
            return set(self._records)

    def consume(
        self,
        token: str | None,
        *,
        profile_id: str,
        scoped_session_event_id: int,
        intent_digest: str,
    ) -> bool:
        """Internal primitive only in v19; no REST/MCP path calls this method."""
        if not token:
            return False
        token_digest = self.digest(token)
        now = float(self._clock())
        with self._lock:
            self._prune_locked(now)
            record = self._records.pop(token_digest, None)
        if record is None:
            return False
        return bool(
            record.profile_id == profile_id
            and record.scoped_session_event_id == int(scoped_session_event_id)
            and record.intent_digest == intent_digest
            and record.expires_at_epoch > now
        )

    def clear(self) -> None:
        with self._lock:
            self._records.clear()


def latest_dynamic_scoped_grant_events(
    events: list[dict[str, Any]],
) -> dict[str, DynamicScopedGrantEvent]:
    latest: dict[str, DynamicScopedGrantEvent] = {}
    ordered = sorted(
        (DynamicScopedGrantEvent.model_validate(item) for item in events),
        key=lambda item: int(item.event_id or 0),
        reverse=True,
    )
    for event in ordered:
        latest.setdefault(event.profile_id, event)
    return latest


def current_dynamic_scoped_grant_states(
    events: list[dict[str, Any]],
    session_events: dict[int, DynamicScopedSessionEvent],
    session_states: dict[str, CurrentDynamicScopedSessionState],
    live_token_digests: set[str],
    *,
    now: datetime | None = None,
) -> dict[str, CurrentDynamicScopedGrantState]:
    current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    rendered: dict[str, CurrentDynamicScopedGrantState] = {}
    for profile_id, event in latest_dynamic_scoped_grant_events(events).items():
        session_event = session_events.get(event.scoped_session_event_id)
        session_state = session_states.get(profile_id)
        current_session_id = (
            int(session_state.event_id)
            if session_state is not None and session_state.event_id is not None
            else None
        )
        session_binding = bool(
            session_event is not None
            and session_state is not None
            and current_session_id == event.scoped_session_event_id
            and session_state.session_authorized
            and session_state.handoff_binding_current
            and session_state.session_binding_current
            and session_state.unexpired
            and session_event.action == "session_authorized"
            and session_event.session_authorized
            and session_event.evidence_fingerprint == event.scoped_session_evidence_fingerprint
            and session_event.session_fingerprint == event.session_fingerprint
            and any(
                item.purpose == "target"
                and item.operation == event.operation
                and item.parameters == event.parameters
                and item.intent_digest == event.intent_digest
                for item in session_event.commands
            )
        )
        token_live = event.token_digest in live_token_digests
        try:
            unexpired = _parse_iso(event.expires_at) > current_time
        except ValueError:
            unexpired = False
        active = bool(event.grant_issued and session_binding and token_live and unexpired)
        rendered[profile_id] = CurrentDynamicScopedGrantState(
            profile_id=profile_id,
            event_id=event.event_id,
            scoped_session_event_id=event.scoped_session_event_id,
            current_scoped_session_event_id=current_session_id,
            session_binding_current=session_binding,
            token_live_in_process=token_live,
            unexpired=unexpired,
            expires_at=event.expires_at,
            grant_active=active,
        )
    return rendered


def build_dynamic_scoped_grant_ledger_view(
    events: list[dict[str, Any]],
    session_events: dict[int, DynamicScopedSessionEvent],
    session_states: dict[str, CurrentDynamicScopedSessionState],
    live_token_digests: set[str],
    *,
    now: datetime | None = None,
) -> DynamicScopedGrantLedgerView:
    rendered_events = [DynamicScopedGrantEvent.model_validate(item) for item in events]
    rendered_events.sort(key=lambda item: int(item.event_id or 0), reverse=True)
    current = current_dynamic_scoped_grant_states(
        events,
        session_events,
        session_states,
        live_token_digests,
        now=now,
    )
    return DynamicScopedGrantLedgerView(
        event_count=len(rendered_events),
        active_grant_count=sum(item.grant_active for item in current.values()),
        events=rendered_events,
    )
