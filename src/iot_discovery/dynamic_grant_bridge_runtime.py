from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .dynamic_authority_eligibility import DynamicAuthorityEligibilityEvent
from .dynamic_authority_runtime import (
    _authority_context,
    dynamic_authority_eligibility_event,
)
from .dynamic_grant_bridge import (
    DynamicGrantBridgeEvent,
    build_dynamic_grant_bridge_event,
    build_dynamic_grant_bridge_ledger_view,
    current_dynamic_grant_bridge_states,
    latest_dynamic_grant_bridge_events,
)
from .models import utcnow


DYNAMIC_GRANT_BRIDGE_SCHEMA_VERSION = 16


class DynamicGrantBridgeRequest(BaseModel):
    action: Literal["bridge_prepared", "bridge_cleared"]
    note: str | None = Field(default=None, max_length=500)


def dynamic_grant_bridge_ttl_seconds() -> int:
    raw = os.environ.get("IOT_DISCOVERY_DYNAMIC_GRANT_BRIDGE_TTL_SECONDS", "").strip()
    try:
        value = int(raw) if raw else 60
    except ValueError:
        value = 60
    return max(5, min(300, value))


def _connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path), timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


def ensure_dynamic_grant_bridge_schema(path: str | Path) -> None:
    """Apply the additive v16 grant-bridge preparation ledger migration."""
    with _connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS dynamic_grant_bridge_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN (
                    'bridge_prepared', 'bridge_cleared'
                )),
                authority_eligibility_event_id INTEGER NOT NULL,
                authority_eligibility_evidence_fingerprint TEXT NOT NULL,
                registration_evidence_fingerprint TEXT NOT NULL,
                activation_event_id INTEGER NOT NULL,
                link_event_id INTEGER NOT NULL,
                transition_event_id INTEGER NOT NULL,
                intent_digest TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                evidence_fingerprint TEXT NOT NULL,
                event_json TEXT NOT NULL,
                FOREIGN KEY(authority_eligibility_event_id)
                    REFERENCES dynamic_authority_eligibility_events(id),
                FOREIGN KEY(activation_event_id)
                    REFERENCES dynamic_activation_events(id),
                FOREIGN KEY(link_event_id)
                    REFERENCES dynamic_execution_link_events(id),
                FOREIGN KEY(transition_event_id)
                    REFERENCES dynamic_physical_transition_events(id)
            );
            CREATE INDEX IF NOT EXISTS idx_dynamic_grant_bridge_profile
                ON dynamic_grant_bridge_events(profile_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_grant_bridge_authority
                ON dynamic_grant_bridge_events(authority_eligibility_event_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_grant_bridge_intent
                ON dynamic_grant_bridge_events(intent_digest, id DESC);
            """
        )
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
            (str(DYNAMIC_GRANT_BRIDGE_SCHEMA_VERSION),),
        )


def save_dynamic_grant_bridge_event(path: str | Path, event: dict[str, Any]) -> int:
    with _connect(path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO dynamic_grant_bridge_events(
                recorded_at, profile_id, action,
                authority_eligibility_event_id,
                authority_eligibility_evidence_fingerprint,
                registration_evidence_fingerprint,
                activation_event_id, link_event_id, transition_event_id,
                intent_digest, expires_at, evidence_fingerprint, event_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["recorded_at"],
                event["profile_id"],
                event["action"],
                int(event["authority_eligibility_event_id"]),
                event["authority_eligibility_evidence_fingerprint"],
                event["registration_evidence_fingerprint"],
                int(event["activation_event_id"]),
                int(event["link_event_id"]),
                int(event["transition_event_id"]),
                event["intent_digest"],
                event["expires_at"],
                event["evidence_fingerprint"],
                json.dumps(event, sort_keys=True, separators=(",", ":")),
            ),
        )
        return int(cursor.lastrowid)


def dynamic_grant_bridge_events(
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
                FROM dynamic_grant_bridge_events e
                JOIN (
                    SELECT profile_id, MAX(id) AS max_id
                    FROM dynamic_grant_bridge_events GROUP BY profile_id
                ) latest ON latest.max_id = e.id
                ORDER BY e.id DESC LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id, event_json FROM dynamic_grant_bridge_events ORDER BY id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
    rendered: list[dict[str, Any]] = []
    for row in rows:
        item = json.loads(row["event_json"])
        item["event_id"] = int(row["id"])
        rendered.append(item)
    return rendered


def dynamic_grant_bridge_event(path: str | Path, event_id: int) -> dict[str, Any] | None:
    with _connect(path) as connection:
        row = connection.execute(
            "SELECT id, event_json FROM dynamic_grant_bridge_events WHERE id = ?",
            (int(event_id),),
        ).fetchone()
    if row is None:
        return None
    item = json.loads(row["event_json"])
    item["event_id"] = int(row["id"])
    return item


def _install_store_initialization_hook(app_module: Any) -> None:
    """Keep future SQLiteStore instances on v16 after the v14/v15 hooks."""
    from . import persistence

    store_type = persistence.SQLiteStore
    if getattr(store_type, "_dynamic_grant_bridge_v16_hook", False):
        ensure_dynamic_grant_bridge_schema(app_module.STORE.path)
        return

    original_initialize = store_type._initialize

    def wrapped_initialize(self: Any) -> None:
        original_initialize(self)
        ensure_dynamic_grant_bridge_schema(self.path)

    store_type._initialize = wrapped_initialize  # type: ignore[method-assign]
    store_type._dynamic_grant_bridge_v16_hook = True  # type: ignore[attr-defined]
    persistence.SCHEMA_VERSION = DYNAMIC_GRANT_BRIDGE_SCHEMA_VERSION
    ensure_dynamic_grant_bridge_schema(app_module.STORE.path)


def _authority_event_map(rows: list[dict[str, Any]]) -> dict[int, DynamicAuthorityEligibilityEvent]:
    rendered: dict[int, DynamicAuthorityEligibilityEvent] = {}
    for raw in rows:
        event = DynamicAuthorityEligibilityEvent.model_validate(raw)
        if event.event_id is not None:
            rendered[int(event.event_id)] = event
    return rendered


async def _bridge_context(app_module: Any) -> dict[str, Any]:
    authority = await _authority_context(app_module)
    authority_events = _authority_event_map(authority["eligibility_rows"])
    bridge_rows = dynamic_grant_bridge_events(
        app_module.STORE.path, latest_only=False, limit=5000
    )
    bridge_states = current_dynamic_grant_bridge_states(
        bridge_rows,
        authority_events,
        authority["eligibility_states"],
    )
    return {
        "authority": authority,
        "authority_events": authority_events,
        "bridge_rows": bridge_rows,
        "bridge_states": bridge_states,
    }


def _render_state_response(states: dict[str, Any]) -> dict[str, Any]:
    rendered = sorted(
        (state.model_dump(mode="json") for state in states.values()),
        key=lambda item: item["profile_id"],
    )
    return {
        "state_count": len(rendered),
        "prepared_profile_count": sum(bool(item["bridge_prepared"]) for item in rendered),
        "states": rendered,
        "metadata_only": True,
        "runtime_quarantine_enforced": True,
        "grant_issuance_supported": False,
        "control_grant_issued": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


def _install_mcp_tools(app_module: Any) -> None:
    current_factory = app_module.create_mcp_server
    if getattr(current_factory, "_dynamic_grant_bridge_v16_wrapper", False):
        return

    def wrapped_factory(*args: Any, **kwargs: Any):
        server = current_factory(*args, **kwargs)

        @server.tool(
            description=(
                "List append-only dynamic grant-bridge preparation metadata. Read-only; "
                "bridge preparation never issues a grant or mutates a device."
            )
        )
        async def dynamic_executable_profile_grant_bridge_events(
            latest_only: bool = True,
            limit: int = 1000,
        ) -> dict[str, Any]:
            context = await _bridge_context(app_module)
            rows = dynamic_grant_bridge_events(
                app_module.STORE.path,
                latest_only=bool(latest_only),
                limit=max(1, min(int(limit), 5000)),
            )
            return build_dynamic_grant_bridge_ledger_view(
                rows,
                context["authority_events"],
                context["authority"]["eligibility_states"],
            ).model_dump(mode="json")

        @server.tool(
            description=(
                "Return current dynamic grant-bridge preparation state. Read-only; "
                "expired or stale upstream evidence fails closed."
            )
        )
        async def dynamic_executable_profile_grant_bridge_state() -> dict[str, Any]:
            context = await _bridge_context(app_module)
            return _render_state_response(context["bridge_states"])

        return server

    wrapped_factory._dynamic_grant_bridge_v16_wrapper = True  # type: ignore[attr-defined]
    app_module.create_mcp_server = wrapped_factory


def _install_rest_routes(app_module: Any) -> None:
    if getattr(app_module.app.state, "dynamic_grant_bridge_v16_routes", False):
        return

    @app_module.app.get("/dynamic-executable-profile-grant-bridge-events")
    async def grant_bridge_events_endpoint(
        latest_only: bool = Query(default=True),
        limit: int = Query(default=1000, ge=1, le=5000),
    ) -> dict[str, Any]:
        context = await _bridge_context(app_module)
        rows = dynamic_grant_bridge_events(
            app_module.STORE.path, latest_only=latest_only, limit=limit
        )
        return build_dynamic_grant_bridge_ledger_view(
            rows,
            context["authority_events"],
            context["authority"]["eligibility_states"],
        ).model_dump(mode="json")

    @app_module.app.get("/dynamic-executable-profile-grant-bridge-state")
    async def grant_bridge_state_endpoint() -> dict[str, Any]:
        context = await _bridge_context(app_module)
        return _render_state_response(context["bridge_states"])

    @app_module.app.post(
        "/operator/dynamic-executable-profiles/{profile_id}/grant-bridge"
    )
    async def operator_grant_bridge_endpoint(
        profile_id: str,
        request_body: DynamicGrantBridgeRequest,
        request: Request,
        csrf_token: str | None = Header(
            default=None, alias=app_module.OPERATOR_CSRF_HEADER
        ),
    ) -> dict[str, Any]:
        app_module._require_operator_session(request, csrf_token)
        context = await _bridge_context(app_module)
        prior_event = latest_dynamic_grant_bridge_events(
            context["bridge_rows"]
        ).get(profile_id)
        action = request_body.action

        if action == "bridge_prepared":
            authority_state = context["authority"]["eligibility_states"].get(profile_id)
            if authority_state is None or authority_state.event_id is None:
                raise HTTPException(
                    status_code=409,
                    detail="Current authority-eligibility state is unavailable.",
                )
            authority_event = context["authority_events"].get(int(authority_state.event_id))
            if authority_event is None:
                raise HTTPException(
                    status_code=409,
                    detail="Current authority-eligibility evidence is unavailable.",
                )
            now = utcnow()
            ttl_seconds = dynamic_grant_bridge_ttl_seconds()
            expires_at = (now + timedelta(seconds=ttl_seconds)).isoformat()
        else:
            if prior_event is None or not prior_event.bridge_prepared:
                raise HTTPException(
                    status_code=409,
                    detail="No prepared grant-bridge metadata exists to clear.",
                )
            raw_authority = dynamic_authority_eligibility_event(
                app_module.STORE.path,
                prior_event.authority_eligibility_event_id,
            )
            if raw_authority is None:
                raise HTTPException(
                    status_code=409,
                    detail="Bound authority-eligibility evidence is unavailable for bridge audit closure.",
                )
            authority_event = DynamicAuthorityEligibilityEvent.model_validate(raw_authority)
            authority_state = None
            now = utcnow()
            ttl_seconds = prior_event.ttl_seconds
            expires_at = prior_event.expires_at

        note = str(request_body.note or "").strip() or None
        try:
            event = build_dynamic_grant_bridge_event(
                authority_event,
                authority_state,
                action=action,
                recorded_at=now.isoformat(),
                expires_at=expires_at,
                ttl_seconds=ttl_seconds,
                prior_event=prior_event,
                note=note,
            ).model_dump(mode="json")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        event_id = save_dynamic_grant_bridge_event(app_module.STORE.path, event)
        event["event_id"] = event_id
        refreshed = await _bridge_context(app_module)
        current_state = refreshed["bridge_states"].get(profile_id)
        await app_module.events.publish(
            "control.dynamic_grant_bridge_metadata_recorded",
            {
                "profile_id": profile_id,
                "event_id": event_id,
                "action": action,
                "authority_eligibility_event_id": event["authority_eligibility_event_id"],
                "intent_digest": event["intent_digest"],
                "expires_at": event["expires_at"],
            },
        )
        return {
            "event": event,
            "current_state": (
                current_state.model_dump(mode="json") if current_state else None
            ),
            "metadata_only": True,
            "runtime_quarantine_enforced": True,
            "grant_issuance_supported": False,
            "control_grant_issued": False,
            "control_authority_granted": False,
            "device_mutation_performed": False,
        }

    app_module.app.state.dynamic_grant_bridge_v16_routes = True


def install_dynamic_grant_bridge_runtime(app_module: Any) -> None:
    """Install schema v16 and the non-authoritative grant-bridge preparation surface."""
    _install_store_initialization_hook(app_module)
    _install_mcp_tools(app_module)
    _install_rest_routes(app_module)
