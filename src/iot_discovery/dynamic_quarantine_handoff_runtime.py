from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Literal

from fastapi import Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .dynamic_grant_bridge import DynamicGrantBridgeEvent
from .dynamic_grant_bridge_runtime import (
    _bridge_context,
    dynamic_grant_bridge_event,
)
from .dynamic_quarantine_handoff import (
    DynamicQuarantineHandoffEvent,
    build_dynamic_quarantine_handoff_event,
    build_dynamic_quarantine_handoff_ledger_view,
    current_dynamic_quarantine_handoff_states,
    evaluate_dynamic_quarantine_handoff_admission,
    latest_dynamic_quarantine_handoff_events,
)
from .models import utcnow


DYNAMIC_QUARANTINE_HANDOFF_SCHEMA_VERSION = 17


class DynamicQuarantineHandoffRequest(BaseModel):
    action: Literal["handoff_authorized", "handoff_cleared"]
    note: str | None = Field(default=None, max_length=500)


class DynamicQuarantineHandoffAdmissionRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    adapter_id: str = Field(min_length=1, max_length=128)
    operations: set[str] = Field(min_length=1)
    intent_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def _connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path), timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


def ensure_dynamic_quarantine_handoff_schema(path: str | Path) -> None:
    """Apply the additive v17 quarantine-handoff authorization migration."""
    with _connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS dynamic_quarantine_handoff_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN (
                    'handoff_authorized', 'handoff_cleared'
                )),
                grant_bridge_event_id INTEGER NOT NULL,
                grant_bridge_evidence_fingerprint TEXT NOT NULL,
                authority_eligibility_event_id INTEGER NOT NULL,
                registration_evidence_fingerprint TEXT NOT NULL,
                activation_event_id INTEGER NOT NULL,
                link_event_id INTEGER NOT NULL,
                transition_event_id INTEGER NOT NULL,
                intent_digest TEXT NOT NULL,
                scope_digest TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                evidence_fingerprint TEXT NOT NULL,
                event_json TEXT NOT NULL,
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
            CREATE INDEX IF NOT EXISTS idx_dynamic_quarantine_handoff_profile
                ON dynamic_quarantine_handoff_events(profile_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_quarantine_handoff_bridge
                ON dynamic_quarantine_handoff_events(grant_bridge_event_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_quarantine_handoff_scope
                ON dynamic_quarantine_handoff_events(scope_digest, id DESC);
            """
        )
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
            (str(DYNAMIC_QUARANTINE_HANDOFF_SCHEMA_VERSION),),
        )


def save_dynamic_quarantine_handoff_event(
    path: str | Path,
    event: dict[str, Any],
) -> int:
    with _connect(path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO dynamic_quarantine_handoff_events(
                recorded_at, profile_id, action,
                grant_bridge_event_id, grant_bridge_evidence_fingerprint,
                authority_eligibility_event_id, registration_evidence_fingerprint,
                activation_event_id, link_event_id, transition_event_id,
                intent_digest, scope_digest, expires_at,
                evidence_fingerprint, event_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["recorded_at"],
                event["profile_id"],
                event["action"],
                int(event["grant_bridge_event_id"]),
                event["grant_bridge_evidence_fingerprint"],
                int(event["authority_eligibility_event_id"]),
                event["registration_evidence_fingerprint"],
                int(event["activation_event_id"]),
                int(event["link_event_id"]),
                int(event["transition_event_id"]),
                event["intent_digest"],
                event["scope_digest"],
                event["expires_at"],
                event["evidence_fingerprint"],
                json.dumps(event, sort_keys=True, separators=(",", ":")),
            ),
        )
        return int(cursor.lastrowid)


def dynamic_quarantine_handoff_events(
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
                FROM dynamic_quarantine_handoff_events e
                JOIN (
                    SELECT profile_id, MAX(id) AS max_id
                    FROM dynamic_quarantine_handoff_events GROUP BY profile_id
                ) latest ON latest.max_id = e.id
                ORDER BY e.id DESC LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id, event_json FROM dynamic_quarantine_handoff_events ORDER BY id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
    rendered: list[dict[str, Any]] = []
    for row in rows:
        item = json.loads(row["event_json"])
        item["event_id"] = int(row["id"])
        rendered.append(item)
    return rendered


def dynamic_quarantine_handoff_event(
    path: str | Path,
    event_id: int,
) -> dict[str, Any] | None:
    with _connect(path) as connection:
        row = connection.execute(
            "SELECT id, event_json FROM dynamic_quarantine_handoff_events WHERE id = ?",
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
    if getattr(store_type, "_dynamic_quarantine_handoff_v17_hook", False):
        ensure_dynamic_quarantine_handoff_schema(app_module.STORE.path)
        return

    original_initialize = store_type._initialize

    def wrapped_initialize(self: Any) -> None:
        original_initialize(self)
        ensure_dynamic_quarantine_handoff_schema(self.path)

    store_type._initialize = wrapped_initialize  # type: ignore[method-assign]
    store_type._dynamic_quarantine_handoff_v17_hook = True  # type: ignore[attr-defined]
    persistence.SCHEMA_VERSION = DYNAMIC_QUARANTINE_HANDOFF_SCHEMA_VERSION
    ensure_dynamic_quarantine_handoff_schema(app_module.STORE.path)


def _bridge_event_map(rows: list[dict[str, Any]]) -> dict[int, DynamicGrantBridgeEvent]:
    rendered: dict[int, DynamicGrantBridgeEvent] = {}
    for raw in rows:
        event = DynamicGrantBridgeEvent.model_validate(raw)
        if event.event_id is not None:
            rendered[int(event.event_id)] = event
    return rendered


async def _handoff_context(app_module: Any) -> dict[str, Any]:
    bridge = await _bridge_context(app_module)
    bridge_events = _bridge_event_map(bridge["bridge_rows"])
    handoff_rows = dynamic_quarantine_handoff_events(
        app_module.STORE.path, latest_only=False, limit=5000
    )
    handoff_states = current_dynamic_quarantine_handoff_states(
        handoff_rows,
        bridge_events,
        bridge["bridge_states"],
    )
    return {
        "bridge": bridge,
        "bridge_events": bridge_events,
        "handoff_rows": handoff_rows,
        "handoff_states": handoff_states,
    }


def _render_state_response(states: dict[str, Any]) -> dict[str, Any]:
    rendered = sorted(
        (state.model_dump(mode="json") for state in states.values()),
        key=lambda item: item["profile_id"],
    )
    return {
        "state_count": len(rendered),
        "authorized_profile_count": sum(bool(item["handoff_authorized"]) for item in rendered),
        "states": rendered,
        "metadata_only": True,
        "exact_scope_required": True,
        "generic_control_policy_reuse_allowed": False,
        "dedicated_scoped_authorization_required": True,
        "runtime_quarantine_enforced": True,
        "runtime_link_preservation_supported": False,
        "grant_issuance_supported": False,
        "control_grant_issued": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


def _admission_for(
    context: dict[str, Any],
    profile_id: str,
    request: DynamicQuarantineHandoffAdmissionRequest,
) -> dict[str, Any]:
    latest = latest_dynamic_quarantine_handoff_events(context["handoff_rows"])
    event = latest.get(profile_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Quarantine-handoff metadata is unavailable.")
    state = context["handoff_states"].get(profile_id)
    return evaluate_dynamic_quarantine_handoff_admission(
        event,
        state,
        requested_device_id=request.device_id,
        requested_adapter_id=request.adapter_id,
        requested_operations=request.operations,
        requested_intent_digest=request.intent_digest,
    ).model_dump(mode="json")


def _install_mcp_tools(app_module: Any) -> None:
    current_factory = app_module.create_mcp_server
    if getattr(current_factory, "_dynamic_quarantine_handoff_v17_wrapper", False):
        return

    def wrapped_factory(*args: Any, **kwargs: Any):
        server = current_factory(*args, **kwargs)

        @server.tool(
            description=(
                "List append-only dynamic quarantine-handoff authorization metadata. "
                "Read-only; no global policy reuse, grant issuance, link preservation, or device mutation."
            )
        )
        async def dynamic_executable_profile_quarantine_handoff_events(
            latest_only: bool = True,
            limit: int = 1000,
        ) -> dict[str, Any]:
            context = await _handoff_context(app_module)
            rows = dynamic_quarantine_handoff_events(
                app_module.STORE.path,
                latest_only=bool(latest_only),
                limit=max(1, min(int(limit), 5000)),
            )
            return build_dynamic_quarantine_handoff_ledger_view(
                rows,
                context["bridge_events"],
                context["bridge"]["bridge_states"],
            ).model_dump(mode="json")

        @server.tool(
            description=(
                "Return current dynamic quarantine-handoff authorization state. "
                "Read-only; expired or stale bridge evidence fails closed."
            )
        )
        async def dynamic_executable_profile_quarantine_handoff_state() -> dict[str, Any]:
            context = await _handoff_context(app_module)
            return _render_state_response(context["handoff_states"])

        @server.tool(
            description=(
                "Evaluate a proposed dedicated scoped authorization against a current quarantine handoff. "
                "Read-only; admission-ready does not issue a grant or preserve a runtime link."
            )
        )
        async def dynamic_executable_profile_quarantine_handoff_admission(
            profile_id: str,
            device_id: str,
            adapter_id: str,
            operations: list[str],
            intent_digest: str,
        ) -> dict[str, Any]:
            request = DynamicQuarantineHandoffAdmissionRequest(
                device_id=device_id,
                adapter_id=adapter_id,
                operations=set(operations),
                intent_digest=intent_digest,
            )
            context = await _handoff_context(app_module)
            return _admission_for(context, profile_id, request)

        return server

    wrapped_factory._dynamic_quarantine_handoff_v17_wrapper = True  # type: ignore[attr-defined]
    app_module.create_mcp_server = wrapped_factory


def _install_rest_routes(app_module: Any) -> None:
    if getattr(app_module.app.state, "dynamic_quarantine_handoff_v17_routes", False):
        return

    @app_module.app.get("/dynamic-executable-profile-quarantine-handoff-events")
    async def quarantine_handoff_events_endpoint(
        latest_only: bool = Query(default=True),
        limit: int = Query(default=1000, ge=1, le=5000),
    ) -> dict[str, Any]:
        context = await _handoff_context(app_module)
        rows = dynamic_quarantine_handoff_events(
            app_module.STORE.path, latest_only=latest_only, limit=limit
        )
        return build_dynamic_quarantine_handoff_ledger_view(
            rows,
            context["bridge_events"],
            context["bridge"]["bridge_states"],
        ).model_dump(mode="json")

    @app_module.app.get("/dynamic-executable-profile-quarantine-handoff-state")
    async def quarantine_handoff_state_endpoint() -> dict[str, Any]:
        context = await _handoff_context(app_module)
        return _render_state_response(context["handoff_states"])

    @app_module.app.post(
        "/dynamic-executable-profiles/{profile_id}/quarantine-handoff-admission"
    )
    async def quarantine_handoff_admission_endpoint(
        profile_id: str,
        request_body: DynamicQuarantineHandoffAdmissionRequest,
    ) -> dict[str, Any]:
        context = await _handoff_context(app_module)
        return _admission_for(context, profile_id, request_body)

    @app_module.app.post(
        "/operator/dynamic-executable-profiles/{profile_id}/quarantine-handoff"
    )
    async def operator_quarantine_handoff_endpoint(
        profile_id: str,
        request_body: DynamicQuarantineHandoffRequest,
        request: Request,
        csrf_token: str | None = Header(
            default=None, alias=app_module.OPERATOR_CSRF_HEADER
        ),
    ) -> dict[str, Any]:
        app_module._require_operator_session(request, csrf_token)
        context = await _handoff_context(app_module)
        prior_event = latest_dynamic_quarantine_handoff_events(
            context["handoff_rows"]
        ).get(profile_id)
        action = request_body.action

        if action == "handoff_authorized":
            bridge_state = context["bridge"]["bridge_states"].get(profile_id)
            if bridge_state is None or bridge_state.event_id is None:
                raise HTTPException(
                    status_code=409,
                    detail="Current grant-bridge state is unavailable.",
                )
            bridge_event = context["bridge_events"].get(int(bridge_state.event_id))
            if bridge_event is None:
                raise HTTPException(
                    status_code=409,
                    detail="Current grant-bridge evidence is unavailable.",
                )
        else:
            if prior_event is None or not prior_event.handoff_authorized:
                raise HTTPException(
                    status_code=409,
                    detail="No authorized quarantine-handoff metadata exists to clear.",
                )
            raw_bridge = dynamic_grant_bridge_event(
                app_module.STORE.path,
                prior_event.grant_bridge_event_id,
            )
            if raw_bridge is None:
                raise HTTPException(
                    status_code=409,
                    detail="Bound grant-bridge evidence is unavailable for handoff audit closure.",
                )
            bridge_event = DynamicGrantBridgeEvent.model_validate(raw_bridge)
            bridge_state = None

        note = str(request_body.note or "").strip() or None
        try:
            event = build_dynamic_quarantine_handoff_event(
                bridge_event,
                bridge_state,
                action=action,
                recorded_at=utcnow().isoformat(),
                prior_event=prior_event,
                note=note,
            ).model_dump(mode="json")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        event_id = save_dynamic_quarantine_handoff_event(app_module.STORE.path, event)
        event["event_id"] = event_id
        refreshed = await _handoff_context(app_module)
        current_state = refreshed["handoff_states"].get(profile_id)
        await app_module.events.publish(
            "control.dynamic_quarantine_handoff_metadata_recorded",
            {
                "profile_id": profile_id,
                "event_id": event_id,
                "action": action,
                "grant_bridge_event_id": event["grant_bridge_event_id"],
                "scope_digest": event["scope_digest"],
                "expires_at": event["expires_at"],
            },
        )
        return {
            "event": event,
            "current_state": (
                current_state.model_dump(mode="json") if current_state else None
            ),
            "metadata_only": True,
            "exact_scope_required": True,
            "generic_control_policy_reuse_allowed": False,
            "dedicated_scoped_authorization_required": True,
            "runtime_quarantine_enforced": True,
            "runtime_link_preservation_supported": False,
            "grant_issuance_supported": False,
            "control_grant_issued": False,
            "control_authority_granted": False,
            "device_mutation_performed": False,
        }

    app_module.app.state.dynamic_quarantine_handoff_v17_routes = True


def install_dynamic_quarantine_handoff_runtime(app_module: Any) -> None:
    """Install schema v17 and the non-authoritative scoped quarantine-handoff surface."""
    _install_store_initialization_hook(app_module)
    _install_mcp_tools(app_module)
    _install_rest_routes(app_module)
