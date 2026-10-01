from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .dynamic_scoped_grant import (
    DynamicScopedGrantEvent,
    DynamicScopedGrantTokenStore,
    build_dynamic_scoped_grant_event,
    build_dynamic_scoped_grant_ledger_view,
    current_dynamic_scoped_grant_states,
    evaluate_dynamic_scoped_grant_admission,
    latest_dynamic_scoped_grant_events,
    scoped_grant_ttl_seconds,
)
from .dynamic_scoped_session import DynamicScopedSessionEvent
from .dynamic_scoped_session_runtime import (
    _scoped_session_context,
    dynamic_scoped_session_event,
)
from .models import utcnow


DYNAMIC_SCOPED_GRANT_SCHEMA_VERSION = 19
SCOPED_GRANT_TOKENS = DynamicScopedGrantTokenStore()


class DynamicScopedGrantRequest(BaseModel):
    action: Literal["grant_issued", "grant_revoked"]
    operation: str | None = Field(default=None, max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)
    note: str | None = Field(default=None, max_length=500)


class DynamicScopedGrantAdmissionRequest(BaseModel):
    operation: str = Field(min_length=1, max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)


def _connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path), timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


def ensure_dynamic_scoped_grant_schema(path: str | Path) -> None:
    """Apply the additive v19 dormant scoped-grant migration."""
    with _connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS dynamic_scoped_grant_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN (
                    'grant_issued', 'grant_revoked'
                )),
                scoped_session_event_id INTEGER NOT NULL,
                scoped_session_evidence_fingerprint TEXT NOT NULL,
                session_fingerprint TEXT NOT NULL,
                handoff_event_id INTEGER NOT NULL,
                grant_bridge_event_id INTEGER NOT NULL,
                authority_eligibility_event_id INTEGER NOT NULL,
                registration_evidence_fingerprint TEXT NOT NULL,
                activation_event_id INTEGER NOT NULL,
                link_event_id INTEGER NOT NULL,
                transition_event_id INTEGER NOT NULL,
                command_purpose TEXT NOT NULL CHECK(command_purpose IN (
                    'target', 'recovery'
                )),
                operation TEXT NOT NULL,
                intent_digest TEXT NOT NULL,
                token_digest TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                evidence_fingerprint TEXT NOT NULL,
                event_json TEXT NOT NULL,
                FOREIGN KEY(scoped_session_event_id)
                    REFERENCES dynamic_scoped_session_events(id),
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
            CREATE INDEX IF NOT EXISTS idx_dynamic_scoped_grant_profile
                ON dynamic_scoped_grant_events(profile_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_scoped_grant_session
                ON dynamic_scoped_grant_events(scoped_session_event_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_scoped_grant_token
                ON dynamic_scoped_grant_events(token_digest, id DESC);
            """
        )
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
            (str(DYNAMIC_SCOPED_GRANT_SCHEMA_VERSION),),
        )


def save_dynamic_scoped_grant_event(path: str | Path, event: dict[str, Any]) -> int:
    # event_json contains only token_digest; raw grant material is never persisted.
    if "grant" in event or "token" in event:
        raise ValueError("Raw scoped-grant material must never be persisted.")
    with _connect(path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO dynamic_scoped_grant_events(
                recorded_at, profile_id, action,
                scoped_session_event_id, scoped_session_evidence_fingerprint,
                session_fingerprint, handoff_event_id, grant_bridge_event_id,
                authority_eligibility_event_id, registration_evidence_fingerprint,
                activation_event_id, link_event_id, transition_event_id,
                command_purpose, operation, intent_digest, token_digest,
                expires_at, evidence_fingerprint, event_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["recorded_at"],
                event["profile_id"],
                event["action"],
                int(event["scoped_session_event_id"]),
                event["scoped_session_evidence_fingerprint"],
                event["session_fingerprint"],
                int(event["handoff_event_id"]),
                int(event["grant_bridge_event_id"]),
                int(event["authority_eligibility_event_id"]),
                event["registration_evidence_fingerprint"],
                int(event["activation_event_id"]),
                int(event["link_event_id"]),
                int(event["transition_event_id"]),
                event["command_purpose"],
                event["operation"],
                event["intent_digest"],
                event["token_digest"],
                event["expires_at"],
                event["evidence_fingerprint"],
                json.dumps(event, sort_keys=True, separators=(",", ":")),
            ),
        )
        return int(cursor.lastrowid)


def dynamic_scoped_grant_events(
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
                FROM dynamic_scoped_grant_events e
                JOIN (
                    SELECT profile_id, MAX(id) AS max_id
                    FROM dynamic_scoped_grant_events GROUP BY profile_id
                ) latest ON latest.max_id = e.id
                ORDER BY e.id DESC LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id, event_json FROM dynamic_scoped_grant_events ORDER BY id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
    rendered: list[dict[str, Any]] = []
    for row in rows:
        item = json.loads(row["event_json"])
        item["event_id"] = int(row["id"])
        rendered.append(item)
    return rendered


def dynamic_scoped_grant_event(path: str | Path, event_id: int) -> dict[str, Any] | None:
    with _connect(path) as connection:
        row = connection.execute(
            "SELECT id, event_json FROM dynamic_scoped_grant_events WHERE id = ?",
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
    if getattr(store_type, "_dynamic_scoped_grant_v19_hook", False):
        ensure_dynamic_scoped_grant_schema(app_module.STORE.path)
        return

    original_initialize = store_type._initialize

    def wrapped_initialize(self: Any) -> None:
        original_initialize(self)
        ensure_dynamic_scoped_grant_schema(self.path)

    store_type._initialize = wrapped_initialize  # type: ignore[method-assign]
    store_type._dynamic_scoped_grant_v19_hook = True  # type: ignore[attr-defined]
    persistence.SCHEMA_VERSION = DYNAMIC_SCOPED_GRANT_SCHEMA_VERSION
    ensure_dynamic_scoped_grant_schema(app_module.STORE.path)


def _session_event_map(rows: list[dict[str, Any]]) -> dict[int, DynamicScopedSessionEvent]:
    rendered: dict[int, DynamicScopedSessionEvent] = {}
    for raw in rows:
        event = DynamicScopedSessionEvent.model_validate(raw)
        if event.event_id is not None:
            rendered[int(event.event_id)] = event
    return rendered


async def _scoped_grant_context(app_module: Any) -> dict[str, Any]:
    session = await _scoped_session_context(app_module)
    session_events = _session_event_map(session["session_rows"])
    grant_rows = dynamic_scoped_grant_events(
        app_module.STORE.path, latest_only=False, limit=5000
    )
    live_digests = SCOPED_GRANT_TOKENS.live_digests()
    grant_states = current_dynamic_scoped_grant_states(
        grant_rows,
        session_events,
        session["session_states"],
        live_digests,
    )
    return {
        "session": session,
        "session_events": session_events,
        "grant_rows": grant_rows,
        "grant_states": grant_states,
        "live_digests": live_digests,
    }


def _render_state_response(states: dict[str, Any]) -> dict[str, Any]:
    rendered = sorted(
        (state.model_dump(mode="json") for state in states.values()),
        key=lambda item: item["profile_id"],
    )
    return {
        "state_count": len(rendered),
        "active_grant_count": sum(bool(item["grant_active"]) for item in rendered),
        "states": rendered,
        "target_only_issuance": True,
        "single_use": True,
        "raw_token_persisted": False,
        "restart_invalidates_token": True,
        "generic_control_policy_reuse_allowed": False,
        "runtime_quarantine_enforced": True,
        "runtime_link_preservation_supported": False,
        "execution_supported": False,
        "execution_authority_available": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


def _admission_for(
    context: dict[str, Any],
    profile_id: str,
    request: DynamicScopedGrantAdmissionRequest,
) -> dict[str, Any]:
    latest = {
        item.profile_id: item
        for item in (
            DynamicScopedSessionEvent.model_validate(raw)
            for raw in context["session"]["session_rows"]
        )
        if item.event_id == context["session"]["session_states"].get(item.profile_id, object()).event_id
    }
    event = latest.get(profile_id)
    if event is None:
        # Fall back to latest persisted v18 event so denial remains explicit rather than 500.
        ordered = sorted(
            (
                DynamicScopedSessionEvent.model_validate(raw)
                for raw in context["session"]["session_rows"]
                if raw.get("profile_id") == profile_id
            ),
            key=lambda item: int(item.event_id or 0),
            reverse=True,
        )
        event = ordered[0] if ordered else None
    if event is None:
        raise HTTPException(status_code=404, detail="Scoped-session authorization metadata is unavailable.")
    state = context["session"]["session_states"].get(profile_id)
    return evaluate_dynamic_scoped_grant_admission(
        event,
        state,
        operation=request.operation,
        parameters=request.parameters,
    ).model_dump(mode="json")


def _grant_expiry(session_event: DynamicScopedSessionEvent, recorded_at: str) -> str:
    recorded = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
    if recorded.tzinfo is None:
        recorded = recorded.replace(tzinfo=timezone.utc)
    parent = datetime.fromisoformat(session_event.expires_at.replace("Z", "+00:00"))
    if parent.tzinfo is None:
        parent = parent.replace(tzinfo=timezone.utc)
    expiry = min(parent.timestamp(), recorded.timestamp() + scoped_grant_ttl_seconds())
    return datetime.fromtimestamp(expiry, timezone.utc).isoformat().replace("+00:00", "Z")


def _install_mcp_tools(app_module: Any) -> None:
    current_factory = app_module.create_mcp_server
    if getattr(current_factory, "_dynamic_scoped_grant_v19_wrapper", False):
        return

    def wrapped_factory(*args: Any, **kwargs: Any):
        server = current_factory(*args, **kwargs)

        @server.tool(
            description=(
                "List append-only dormant dynamic scoped-grant audit metadata. "
                "Raw grant tokens are never exposed; no execution path exists in v19."
            )
        )
        async def dynamic_executable_profile_scoped_grant_events(
            latest_only: bool = True,
            limit: int = 1000,
        ) -> dict[str, Any]:
            context = await _scoped_grant_context(app_module)
            rows = dynamic_scoped_grant_events(
                app_module.STORE.path,
                latest_only=bool(latest_only),
                limit=max(1, min(int(limit), 5000)),
            )
            return build_dynamic_scoped_grant_ledger_view(
                rows,
                context["session_events"],
                context["session"]["session_states"],
                context["live_digests"],
            ).model_dump(mode="json")

        @server.tool(
            description=(
                "Return current dormant dynamic scoped-grant state. "
                "Read-only; process restart, expiry, or v18 drift fails closed."
            )
        )
        async def dynamic_executable_profile_scoped_grant_state() -> dict[str, Any]:
            context = await _scoped_grant_context(app_module)
            return _render_state_response(context["grant_states"])

        @server.tool(
            description=(
                "Evaluate target-only v19 grant issuance admission for one exact command intent. "
                "Read-only; this does not mint or expose a grant token."
            )
        )
        async def dynamic_executable_profile_scoped_grant_admission(
            profile_id: str,
            operation: str,
            parameters: dict[str, Any],
        ) -> dict[str, Any]:
            context = await _scoped_grant_context(app_module)
            return _admission_for(
                context,
                profile_id,
                DynamicScopedGrantAdmissionRequest(
                    operation=operation,
                    parameters=parameters,
                ),
            )

        return server

    wrapped_factory._dynamic_scoped_grant_v19_wrapper = True  # type: ignore[attr-defined]
    app_module.create_mcp_server = wrapped_factory


def _install_rest_routes(app_module: Any) -> None:
    if getattr(app_module.app.state, "dynamic_scoped_grant_v19_routes", False):
        return

    @app_module.app.get("/dynamic-executable-profile-scoped-grant-events")
    async def scoped_grant_events_endpoint(
        latest_only: bool = Query(default=True),
        limit: int = Query(default=1000, ge=1, le=5000),
    ) -> dict[str, Any]:
        context = await _scoped_grant_context(app_module)
        rows = dynamic_scoped_grant_events(
            app_module.STORE.path, latest_only=latest_only, limit=limit
        )
        return build_dynamic_scoped_grant_ledger_view(
            rows,
            context["session_events"],
            context["session"]["session_states"],
            context["live_digests"],
        ).model_dump(mode="json")

    @app_module.app.get("/dynamic-executable-profile-scoped-grant-state")
    async def scoped_grant_state_endpoint() -> dict[str, Any]:
        context = await _scoped_grant_context(app_module)
        return _render_state_response(context["grant_states"])

    @app_module.app.post(
        "/dynamic-executable-profiles/{profile_id}/scoped-grant-admission"
    )
    async def scoped_grant_admission_endpoint(
        profile_id: str,
        request_body: DynamicScopedGrantAdmissionRequest,
    ) -> dict[str, Any]:
        context = await _scoped_grant_context(app_module)
        return _admission_for(context, profile_id, request_body)

    @app_module.app.post(
        "/operator/dynamic-executable-profiles/{profile_id}/scoped-grant"
    )
    async def operator_scoped_grant_endpoint(
        profile_id: str,
        request_body: DynamicScopedGrantRequest,
        request: Request,
        csrf_token: str | None = Header(
            default=None, alias=app_module.OPERATOR_CSRF_HEADER
        ),
    ) -> dict[str, Any]:
        app_module._require_operator_session(request, csrf_token)
        context = await _scoped_grant_context(app_module)
        prior_event = latest_dynamic_scoped_grant_events(
            context["grant_rows"]
        ).get(profile_id)
        prior_state = context["grant_states"].get(profile_id)
        action = request_body.action
        note = str(request_body.note or "").strip() or None

        raw_token: str | None = None
        token_digest: str

        if action == "grant_issued":
            session_state = context["session"]["session_states"].get(profile_id)
            if session_state is None or session_state.event_id is None:
                raise HTTPException(status_code=409, detail="Current v18 scoped session is unavailable.")
            session_event = context["session_events"].get(int(session_state.event_id))
            if session_event is None:
                raise HTTPException(status_code=409, detail="Current v18 scoped-session evidence is unavailable.")
            operation = str(request_body.operation or "").strip()
            if not operation:
                raise HTTPException(status_code=422, detail="operation is required for grant issuance.")
            admission = evaluate_dynamic_scoped_grant_admission(
                session_event,
                session_state,
                operation=operation,
                parameters=request_body.parameters,
            )
            if not admission.issuance_ready:
                raise HTTPException(status_code=409, detail="; ".join(admission.blockers))
            recorded_at = utcnow().isoformat()
            expires_at = _grant_expiry(session_event, recorded_at)
            active_prior = prior_event if prior_state is not None and prior_state.grant_active else None
            try:
                raw_token, token_digest = SCOPED_GRANT_TOKENS.issue(
                    profile_id=profile_id,
                    scoped_session_event_id=int(session_event.event_id),
                    intent_digest=admission.requested_intent_digest,
                    expires_at=expires_at,
                )
                event = build_dynamic_scoped_grant_event(
                    session_event,
                    session_state,
                    action=action,
                    recorded_at=recorded_at,
                    token_digest=token_digest,
                    operation=operation,
                    parameters=request_body.parameters,
                    prior_event=active_prior,
                    note=note,
                ).model_dump(mode="json")
                if event["expires_at"] != expires_at:
                    raise RuntimeError("Scoped grant expiry derivation mismatch.")
                event_id = save_dynamic_scoped_grant_event(app_module.STORE.path, event)
            except Exception:
                if 'token_digest' in locals():
                    SCOPED_GRANT_TOKENS.revoke_digest(token_digest)
                raise
        else:
            if prior_event is None or not prior_event.grant_issued:
                raise HTTPException(status_code=409, detail="No issued scoped grant exists to revoke.")
            raw_session = dynamic_scoped_session_event(
                app_module.STORE.path,
                prior_event.scoped_session_event_id,
            )
            if raw_session is None:
                raise HTTPException(status_code=409, detail="Bound v18 scoped-session evidence is unavailable.")
            session_event = DynamicScopedSessionEvent.model_validate(raw_session)
            token_digest = prior_event.token_digest
            event = build_dynamic_scoped_grant_event(
                session_event,
                None,
                action=action,
                recorded_at=utcnow().isoformat(),
                token_digest=token_digest,
                operation=prior_event.operation,
                parameters=prior_event.parameters,
                prior_event=prior_event,
                note=note,
            ).model_dump(mode="json")
            SCOPED_GRANT_TOKENS.revoke_digest(token_digest)
            event_id = save_dynamic_scoped_grant_event(app_module.STORE.path, event)

        event["event_id"] = event_id
        refreshed = await _scoped_grant_context(app_module)
        current_state = refreshed["grant_states"].get(profile_id)
        await app_module.events.publish(
            "control.dynamic_scoped_grant_metadata_recorded",
            {
                "profile_id": profile_id,
                "event_id": event_id,
                "action": action,
                "scoped_session_event_id": event["scoped_session_event_id"],
                "intent_digest": event["intent_digest"],
                "expires_at": event["expires_at"],
            },
        )
        response = {
            "event": event,
            "current_state": (
                current_state.model_dump(mode="json") if current_state else None
            ),
            "target_only_issuance": True,
            "single_use": True,
            "raw_token_persisted": False,
            "restart_invalidates_token": True,
            "generic_control_policy_reuse_allowed": False,
            "runtime_quarantine_enforced": True,
            "runtime_link_preservation_supported": False,
            "execution_supported": False,
            "execution_authority_available": False,
            "control_authority_granted": False,
            "device_mutation_performed": False,
        }
        if raw_token is not None:
            # Returned exactly once to the paired operator caller; never persisted or published.
            response["grant"] = raw_token
        return response

    app_module.app.state.dynamic_scoped_grant_v19_routes = True


def install_dynamic_scoped_grant_runtime(app_module: Any) -> None:
    """Install schema v19 and dormant target-only scoped-grant issuance."""
    _install_store_initialization_hook(app_module)
    _install_mcp_tools(app_module)
    _install_rest_routes(app_module)
