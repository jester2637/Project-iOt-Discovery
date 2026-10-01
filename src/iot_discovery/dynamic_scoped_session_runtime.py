from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Literal

from fastapi import Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .dynamic_quarantine_handoff import DynamicQuarantineHandoffEvent
from .dynamic_quarantine_handoff_runtime import (
    _handoff_context,
    dynamic_quarantine_handoff_event,
)
from .dynamic_scoped_session import (
    DynamicScopedSessionEvent,
    build_dynamic_scoped_session_event,
    build_dynamic_scoped_session_ledger_view,
    current_dynamic_scoped_session_states,
    evaluate_dynamic_scoped_session_admission,
    latest_dynamic_scoped_session_events,
)
from .models import utcnow


DYNAMIC_SCOPED_SESSION_SCHEMA_VERSION = 18


class DynamicScopedSessionRequest(BaseModel):
    action: Literal["session_authorized", "session_cleared"]
    note: str | None = Field(default=None, max_length=500)


class DynamicScopedSessionAdmissionRequest(BaseModel):
    operation: str = Field(min_length=1, max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)


def _connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path), timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


def ensure_dynamic_scoped_session_schema(path: str | Path) -> None:
    """Apply the additive v18 fresh scoped-session authorization migration."""
    with _connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS dynamic_scoped_session_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN (
                    'session_authorized', 'session_cleared'
                )),
                handoff_event_id INTEGER NOT NULL,
                handoff_evidence_fingerprint TEXT NOT NULL,
                grant_bridge_event_id INTEGER NOT NULL,
                authority_eligibility_event_id INTEGER NOT NULL,
                registration_evidence_fingerprint TEXT NOT NULL,
                activation_event_id INTEGER NOT NULL,
                link_event_id INTEGER NOT NULL,
                transition_event_id INTEGER NOT NULL,
                handoff_scope_digest TEXT NOT NULL,
                session_fingerprint TEXT NOT NULL,
                target_intent_digest TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                evidence_fingerprint TEXT NOT NULL,
                event_json TEXT NOT NULL,
                FOREIGN KEY(handoff_event_id)
                    REFERENCES dynamic_quarantine_handoff_events(id),
                FOREIGN KEY(grant_bridge_event_id)
                    REFERENCES dynamic_grant_bridge_events(id),
                FOREIGN KEY(authority_eligibility_event_id)
                    REFERENCES dynamic_authority_eligibility_events(id),
                FOREIGN KEY(activation_event_id)
                    REFERENCES dynamic_activation_events(id),
                FOREIGN KEY(link_event_id)
                    REFERENCES dynamic_execution_link_events(id),
                FOREIGN KEY(transition_event_id)
                    REFERENCES dynamic_physical_transition_events(id)
            );
            CREATE INDEX IF NOT EXISTS idx_dynamic_scoped_session_profile
                ON dynamic_scoped_session_events(profile_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_scoped_session_handoff
                ON dynamic_scoped_session_events(handoff_event_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_scoped_session_fingerprint
                ON dynamic_scoped_session_events(session_fingerprint, id DESC);
            """
        )
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
            (str(DYNAMIC_SCOPED_SESSION_SCHEMA_VERSION),),
        )


def save_dynamic_scoped_session_event(path: str | Path, event: dict[str, Any]) -> int:
    with _connect(path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO dynamic_scoped_session_events(
                recorded_at, profile_id, action,
                handoff_event_id, handoff_evidence_fingerprint,
                grant_bridge_event_id, authority_eligibility_event_id,
                registration_evidence_fingerprint,
                activation_event_id, link_event_id, transition_event_id,
                handoff_scope_digest, session_fingerprint,
                target_intent_digest, expires_at,
                evidence_fingerprint, event_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["recorded_at"],
                event["profile_id"],
                event["action"],
                int(event["handoff_event_id"]),
                event["handoff_evidence_fingerprint"],
                int(event["grant_bridge_event_id"]),
                int(event["authority_eligibility_event_id"]),
                event["registration_evidence_fingerprint"],
                int(event["activation_event_id"]),
                int(event["link_event_id"]),
                int(event["transition_event_id"]),
                event["handoff_scope_digest"],
                event["session_fingerprint"],
                event["target_intent_digest"],
                event["expires_at"],
                event["evidence_fingerprint"],
                json.dumps(event, sort_keys=True, separators=(",", ":")),
            ),
        )
        return int(cursor.lastrowid)


def dynamic_scoped_session_events(
    path: str | Path,
    *,
    latest_only: bool = False,
    limit: int = 1000,
) -> list[dict[str, Any]]:
    bounded = max(1, min(int(limit), 5000))
    with _connect(path) as connection:
        if latest_only:
            rows = connection.execute(
                """
                SELECT e.id, e.event_json
                FROM dynamic_scoped_session_events e
                JOIN (
                    SELECT profile_id, MAX(id) AS max_id
                    FROM dynamic_scoped_session_events GROUP BY profile_id
                ) latest ON latest.max_id = e.id
                ORDER BY e.id DESC LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id, event_json FROM dynamic_scoped_session_events ORDER BY id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
    rendered: list[dict[str, Any]] = []
    for row in rows:
        item = json.loads(row["event_json"])
        item["event_id"] = int(row["id"])
        rendered.append(item)
    return rendered


def dynamic_scoped_session_event(path: str | Path, event_id: int) -> dict[str, Any] | None:
    with _connect(path) as connection:
        row = connection.execute(
            "SELECT id, event_json FROM dynamic_scoped_session_events WHERE id = ?",
            (int(event_id),),
        ).fetchone()
    if row is None:
        return None
    item = json.loads(row["event_json"])
    item["event_id"] = int(row["id"])
    return item


def _install_store_initialization_hook(app_module: Any) -> None:
    from . import persistence

    store_type = persistence.SQLiteStore
    if getattr(store_type, "_dynamic_scoped_session_v18_hook", False):
        ensure_dynamic_scoped_session_schema(app_module.STORE.path)
        return

    original_initialize = store_type._initialize

    def wrapped_initialize(self: Any) -> None:
        original_initialize(self)
        ensure_dynamic_scoped_session_schema(self.path)

    store_type._initialize = wrapped_initialize  # type: ignore[method-assign]
    store_type._dynamic_scoped_session_v18_hook = True  # type: ignore[attr-defined]
    persistence.SCHEMA_VERSION = DYNAMIC_SCOPED_SESSION_SCHEMA_VERSION
    ensure_dynamic_scoped_session_schema(app_module.STORE.path)


def _handoff_event_map(rows: list[dict[str, Any]]) -> dict[int, DynamicQuarantineHandoffEvent]:
    rendered: dict[int, DynamicQuarantineHandoffEvent] = {}
    for raw in rows:
        event = DynamicQuarantineHandoffEvent.model_validate(raw)
        if event.event_id is not None:
            rendered[int(event.event_id)] = event
    return rendered


async def _scoped_session_context(app_module: Any) -> dict[str, Any]:
    handoff = await _handoff_context(app_module)
    handoff_events = _handoff_event_map(handoff["handoff_rows"])
    session_rows = dynamic_scoped_session_events(
        app_module.STORE.path, latest_only=False, limit=5000
    )
    session_states = current_dynamic_scoped_session_states(
        session_rows,
        handoff_events,
        handoff["handoff_states"],
    )
    return {
        "handoff": handoff,
        "handoff_events": handoff_events,
        "session_rows": session_rows,
        "session_states": session_states,
    }


def _render_state_response(states: dict[str, Any]) -> dict[str, Any]:
    rendered = sorted(
        (state.model_dump(mode="json") for state in states.values()),
        key=lambda item: item["profile_id"],
    )
    return {
        "state_count": len(rendered),
        "authorized_session_count": sum(bool(item["session_authorized"]) for item in rendered),
        "states": rendered,
        "metadata_only": True,
        "fresh_baseline_bound": True,
        "exact_command_intents_required": True,
        "generic_control_policy_reuse_allowed": False,
        "dedicated_scoped_authorization_required": True,
        "runtime_quarantine_enforced": True,
        "runtime_link_preservation_supported": False,
        "control_grant_issuance_supported": False,
        "control_grant_issued": False,
        "execution_supported": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


def _admission_for(
    context: dict[str, Any],
    profile_id: str,
    request: DynamicScopedSessionAdmissionRequest,
) -> dict[str, Any]:
    latest = latest_dynamic_scoped_session_events(context["session_rows"])
    event = latest.get(profile_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Scoped-session authorization metadata is unavailable.")
    state = context["session_states"].get(profile_id)
    return evaluate_dynamic_scoped_session_admission(
        event,
        state,
        operation=request.operation,
        parameters=request.parameters,
    ).model_dump(mode="json")


def _session_seal_blockers(readiness: Any) -> list[str]:
    blockers: list[str] = []
    if not readiness.identity_ready:
        blockers.append("Device identity/address evidence is insufficient for scoped session sealing.")
    if readiness.expected_ip_matches is False:
        blockers.append("Expected profile IP does not match current device identity.")
    if readiness.expected_mac_matches is False:
        blockers.append("Expected profile MAC does not match current device identity.")
    if not readiness.state_key:
        blockers.append("Target operation has no normalized state key for a sealed baseline.")
    if not readiness.state_fresh:
        blockers.append("Target operation requires a fresh normalized baseline state.")
    if readiness.change_needed is not True:
        blockers.append("Target command must represent a real change from the fresh baseline.")
    if not readiness.executor_implemented:
        blockers.append("No implemented executor exists for the scoped-session adapter.")
    return blockers


async def _build_fresh_session(app_module: Any, handoff_event: DynamicQuarantineHandoffEvent):
    profile = handoff_event.profile.model_copy(deep=True)
    target = next((
        item for item in await app_module.registry.list_devices()
        if item.id == profile.device_id
    ), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Scoped-session profile device is not present.")

    provider_id = profile.state_provider_id or profile.adapter_id
    try:
        provider_read = await app_module.read_state_provider(target, provider_id, timeout=3.0)
        await app_module._publish_provider_read(target.id, provider_read)
        fresh_live = await app_module.live_state.get(target.id)
        readiness = app_module.assess_control_readiness(
            target,
            profile.operation,
            profile.target_parameters,
            fresh_live,
            expected_ip=profile.expected_ip,
            expected_mac=profile.expected_mac,
        )
        seal_blockers = _session_seal_blockers(readiness)
        if seal_blockers:
            raise ValueError(" ".join(seal_blockers))
        session = app_module.build_safe_control_session(
            profile,
            target,
            readiness,
            fresh_live,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Fresh scoped-session baseline could not be sealed: {type(exc).__name__}: {exc}",
        ) from exc

    return session, readiness


def _install_mcp_tools(app_module: Any) -> None:
    current_factory = app_module.create_mcp_server
    if getattr(current_factory, "_dynamic_scoped_session_v18_wrapper", False):
        return

    def wrapped_factory(*args: Any, **kwargs: Any):
        server = current_factory(*args, **kwargs)

        @server.tool(
            description=(
                "List append-only fresh dynamic scoped-session authorization metadata. "
                "Read-only; no global policy reuse, grant issuance, execution, or device mutation."
            )
        )
        async def dynamic_executable_profile_scoped_session_events(
            latest_only: bool = True,
            limit: int = 1000,
        ) -> dict[str, Any]:
            context = await _scoped_session_context(app_module)
            rows = dynamic_scoped_session_events(
                app_module.STORE.path,
                latest_only=bool(latest_only),
                limit=max(1, min(int(limit), 5000)),
            )
            return build_dynamic_scoped_session_ledger_view(
                rows,
                context["handoff_events"],
                context["handoff"]["handoff_states"],
            ).model_dump(mode="json")

        @server.tool(
            description=(
                "Return current fresh dynamic scoped-session authorization state. "
                "Read-only; stale handoff evidence or expiry fails closed."
            )
        )
        async def dynamic_executable_profile_scoped_session_state() -> dict[str, Any]:
            context = await _scoped_session_context(app_module)
            return _render_state_response(context["session_states"])

        @server.tool(
            description=(
                "Evaluate one exact command intent against a current fresh scoped session. "
                "Read-only; admission-ready does not issue a grant or execute a command."
            )
        )
        async def dynamic_executable_profile_scoped_session_admission(
            profile_id: str,
            operation: str,
            parameters: dict[str, Any],
        ) -> dict[str, Any]:
            request = DynamicScopedSessionAdmissionRequest(
                operation=operation,
                parameters=parameters,
            )
            context = await _scoped_session_context(app_module)
            return _admission_for(context, profile_id, request)

        return server

    wrapped_factory._dynamic_scoped_session_v18_wrapper = True  # type: ignore[attr-defined]
    app_module.create_mcp_server = wrapped_factory


def _install_rest_routes(app_module: Any) -> None:
    if getattr(app_module.app.state, "dynamic_scoped_session_v18_routes", False):
        return

    @app_module.app.get("/dynamic-executable-profile-scoped-session-events")
    async def scoped_session_events_endpoint(
        latest_only: bool = Query(default=True),
        limit: int = Query(default=1000, ge=1, le=5000),
    ) -> dict[str, Any]:
        context = await _scoped_session_context(app_module)
        rows = dynamic_scoped_session_events(
            app_module.STORE.path, latest_only=latest_only, limit=limit
        )
        return build_dynamic_scoped_session_ledger_view(
            rows,
            context["handoff_events"],
            context["handoff"]["handoff_states"],
        ).model_dump(mode="json")

    @app_module.app.get("/dynamic-executable-profile-scoped-session-state")
    async def scoped_session_state_endpoint() -> dict[str, Any]:
        context = await _scoped_session_context(app_module)
        return _render_state_response(context["session_states"])

    @app_module.app.post(
        "/dynamic-executable-profiles/{profile_id}/scoped-session-admission"
    )
    async def scoped_session_admission_endpoint(
        profile_id: str,
        request_body: DynamicScopedSessionAdmissionRequest,
    ) -> dict[str, Any]:
        context = await _scoped_session_context(app_module)
        return _admission_for(context, profile_id, request_body)

    @app_module.app.post(
        "/operator/dynamic-executable-profiles/{profile_id}/scoped-session"
    )
    async def operator_scoped_session_endpoint(
        profile_id: str,
        request_body: DynamicScopedSessionRequest,
        request: Request,
        csrf_token: str | None = Header(
            default=None, alias=app_module.OPERATOR_CSRF_HEADER
        ),
    ) -> dict[str, Any]:
        app_module._require_operator_session(request, csrf_token)
        context = await _scoped_session_context(app_module)
        prior_event = latest_dynamic_scoped_session_events(
            context["session_rows"]
        ).get(profile_id)
        action = request_body.action

        if action == "session_authorized":
            handoff_state = context["handoff"]["handoff_states"].get(profile_id)
            if handoff_state is None or handoff_state.event_id is None:
                raise HTTPException(
                    status_code=409,
                    detail="Current quarantine-handoff state is unavailable.",
                )
            handoff_event = context["handoff_events"].get(int(handoff_state.event_id))
            if handoff_event is None:
                raise HTTPException(
                    status_code=409,
                    detail="Current quarantine-handoff evidence is unavailable.",
                )
            session, readiness = await _build_fresh_session(app_module, handoff_event)
        else:
            if prior_event is None or not prior_event.session_authorized:
                raise HTTPException(
                    status_code=409,
                    detail="No authorized scoped-session metadata exists to clear.",
                )
            raw_handoff = dynamic_quarantine_handoff_event(
                app_module.STORE.path,
                prior_event.handoff_event_id,
            )
            if raw_handoff is None:
                raise HTTPException(
                    status_code=409,
                    detail="Bound quarantine-handoff evidence is unavailable for session audit closure.",
                )
            handoff_event = DynamicQuarantineHandoffEvent.model_validate(raw_handoff)
            handoff_state = None
            session = prior_event.session.model_copy(deep=True)
            readiness = None

        note = str(request_body.note or "").strip() or None
        try:
            event = build_dynamic_scoped_session_event(
                handoff_event,
                handoff_state,
                session,
                action=action,
                recorded_at=utcnow().isoformat(),
                prior_event=prior_event,
                note=note,
            ).model_dump(mode="json")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        event_id = save_dynamic_scoped_session_event(app_module.STORE.path, event)
        event["event_id"] = event_id
        refreshed = await _scoped_session_context(app_module)
        current_state = refreshed["session_states"].get(profile_id)
        await app_module.events.publish(
            "control.dynamic_scoped_session_metadata_recorded",
            {
                "profile_id": profile_id,
                "event_id": event_id,
                "action": action,
                "handoff_event_id": event["handoff_event_id"],
                "session_fingerprint": event["session_fingerprint"],
                "target_intent_digest": event["target_intent_digest"],
                "expires_at": event["expires_at"],
            },
        )
        return {
            "event": event,
            "current_state": (
                current_state.model_dump(mode="json") if current_state else None
            ),
            "session_seal_ready": bool(readiness is not None),
            "legacy_global_activation_ready": (
                bool(readiness.activation_ready) if readiness is not None else None
            ),
            "metadata_only": True,
            "fresh_baseline_bound": True,
            "exact_command_intents_required": True,
            "generic_control_policy_reuse_allowed": False,
            "dedicated_scoped_authorization_required": True,
            "runtime_quarantine_enforced": True,
            "runtime_link_preservation_supported": False,
            "control_grant_issuance_supported": False,
            "control_grant_issued": False,
            "execution_supported": False,
            "control_authority_granted": False,
            "device_mutation_performed": False,
        }

    app_module.app.state.dynamic_scoped_session_v18_routes = True


def install_dynamic_scoped_session_runtime(app_module: Any) -> None:
    """Install schema v18 and the fresh non-executing scoped-session authorization surface."""
    _install_store_initialization_hook(app_module)
    _install_mcp_tools(app_module)
    _install_rest_routes(app_module)
