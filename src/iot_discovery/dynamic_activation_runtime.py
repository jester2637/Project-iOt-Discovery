from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Literal

from fastapi import Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .control_sessions import SafeControlProfile
from .dynamic_activation_state import (
    DynamicActivationEvent,
    build_dynamic_activation_event,
    build_dynamic_activation_ledger_view,
    current_activation_states,
    latest_activation_state,
)
from .dynamic_execution_links import DynamicExecutionLinkEvent, latest_link_state
from .dynamic_physical_control_authorization import current_transition_states
from .models import utcnow


DYNAMIC_ACTIVATION_SCHEMA_VERSION = 14


class DynamicActivationRequest(BaseModel):
    action: Literal[
        "arm_recorded",
        "arm_cleared",
        "activation_recorded",
        "activation_cleared",
    ]
    note: str | None = Field(default=None, max_length=500)


def _connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path), timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


def ensure_dynamic_activation_schema(path: str | Path) -> None:
    """Apply the additive v14 activation-ledger migration."""
    with _connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS dynamic_activation_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN (
                    'arm_recorded', 'arm_cleared',
                    'activation_recorded', 'activation_cleared'
                )),
                link_event_id INTEGER NOT NULL,
                transition_event_id INTEGER NOT NULL,
                link_evidence_fingerprint TEXT NOT NULL,
                evidence_fingerprint TEXT NOT NULL,
                event_json TEXT NOT NULL,
                FOREIGN KEY(link_event_id) REFERENCES dynamic_execution_link_events(id),
                FOREIGN KEY(transition_event_id) REFERENCES dynamic_physical_transition_events(id)
            );
            CREATE INDEX IF NOT EXISTS idx_dynamic_activation_profile
                ON dynamic_activation_events(profile_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_activation_link
                ON dynamic_activation_events(link_event_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_activation_transition
                ON dynamic_activation_events(transition_event_id, id DESC);
            """
        )
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
            (str(DYNAMIC_ACTIVATION_SCHEMA_VERSION),),
        )


def save_dynamic_activation_event(path: str | Path, event: dict[str, Any]) -> int:
    with _connect(path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO dynamic_activation_events(
                recorded_at, profile_id, action, link_event_id, transition_event_id,
                link_evidence_fingerprint, evidence_fingerprint, event_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["recorded_at"],
                event["profile_id"],
                event["action"],
                int(event["link_event_id"]),
                int(event["transition_event_id"]),
                event["link_evidence_fingerprint"],
                event["evidence_fingerprint"],
                json.dumps(event, sort_keys=True, separators=(",", ":")),
            ),
        )
        return int(cursor.lastrowid)


def dynamic_activation_events(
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
                FROM dynamic_activation_events e
                JOIN (
                    SELECT profile_id, MAX(id) AS max_id
                    FROM dynamic_activation_events GROUP BY profile_id
                ) latest ON latest.max_id = e.id
                ORDER BY e.id DESC LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id, event_json FROM dynamic_activation_events ORDER BY id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
    rendered: list[dict[str, Any]] = []
    for row in rows:
        item = json.loads(row["event_json"])
        item["event_id"] = int(row["id"])
        rendered.append(item)
    return rendered


def dynamic_activation_event(path: str | Path, event_id: int) -> dict[str, Any] | None:
    with _connect(path) as connection:
        row = connection.execute(
            "SELECT id, event_json FROM dynamic_activation_events WHERE id = ?",
            (int(event_id),),
        ).fetchone()
    if row is None:
        return None
    item = json.loads(row["event_json"])
    item["event_id"] = int(row["id"])
    return item


def _install_store_initialization_hook(app_module: Any) -> None:
    """Keep future SQLiteStore instances on v14 without editing the v13 store core."""
    from . import persistence

    store_type = persistence.SQLiteStore
    if getattr(store_type, "_dynamic_activation_v14_hook", False):
        ensure_dynamic_activation_schema(app_module.STORE.path)
        return

    original_initialize = store_type._initialize

    def wrapped_initialize(self: Any) -> None:
        # The v13 initializer owns every table through v13. Run it first, then apply
        # the additive v14 migration and advance schema_meta only after the v14 table
        # and indexes exist.
        original_version = persistence.SCHEMA_VERSION
        persistence.SCHEMA_VERSION = 13
        try:
            original_initialize(self)
        finally:
            persistence.SCHEMA_VERSION = original_version
        ensure_dynamic_activation_schema(self.path)

    store_type._initialize = wrapped_initialize  # type: ignore[method-assign]
    store_type._dynamic_activation_v14_hook = True  # type: ignore[attr-defined]
    persistence.SCHEMA_VERSION = DYNAMIC_ACTIVATION_SCHEMA_VERSION
    ensure_dynamic_activation_schema(app_module.STORE.path)


def _current_context(app_module: Any) -> tuple[
    dict[str, DynamicExecutionLinkEvent], dict[str, Any], list[dict[str, Any]], dict[str, Any]
]:
    link_rows = app_module.STORE.dynamic_execution_link_events(latest_only=False, limit=5000)
    current_links = latest_link_state(link_rows)
    transition_rows = app_module.STORE.dynamic_physical_transition_events(
        latest_only=False, limit=5000
    )
    transition_states = current_transition_states(transition_rows, current_links)
    activation_rows = dynamic_activation_events(
        app_module.STORE.path, latest_only=False, limit=5000
    )
    activation_states = current_activation_states(
        activation_rows, current_links, transition_states
    )
    return current_links, transition_states, activation_rows, activation_states


def _historical_transition_state(
    app_module: Any,
    prior_event: DynamicActivationEvent,
) -> tuple[DynamicExecutionLinkEvent, Any]:
    raw_link = app_module.STORE.dynamic_execution_link_event(int(prior_event.link_event_id))
    if raw_link is None:
        raise HTTPException(
            status_code=409,
            detail="Bound execution-link evidence is unavailable for activation audit closure.",
        )
    link_event = DynamicExecutionLinkEvent.model_validate(raw_link)
    transition_rows = app_module.STORE.dynamic_physical_transition_events(
        latest_only=False, limit=5000
    )
    raw_transition = next(
        (
            item for item in transition_rows
            if int(item.get("event_id") or 0) == int(prior_event.transition_event_id)
        ),
        None,
    )
    if raw_transition is None:
        raise HTTPException(
            status_code=409,
            detail="Bound physical-transition evidence is unavailable for activation audit closure.",
        )
    state = current_transition_states(
        [raw_transition], {prior_event.profile_id: link_event}
    ).get(prior_event.profile_id)
    if state is None:
        raise HTTPException(
            status_code=409,
            detail="Bound physical-transition evidence cannot be reconstructed for audit closure.",
        )
    return link_event, state


def _patch_prerequisite_builders(app_module: Any) -> None:
    """Advertise the v14 mechanism while keeping it non-authority-bearing."""
    from . import mcp_api

    def patch_owner(owner: Any) -> None:
        current = owner.build_dynamic_physical_control_transition_contracts
        if getattr(current, "_dynamic_activation_v14_wrapper", False):
            return

        def wrapped(*args: Any, **kwargs: Any):
            kwargs["audited_activation_state_available"] = True
            return current(*args, **kwargs)

        wrapped._dynamic_activation_v14_wrapper = True  # type: ignore[attr-defined]
        owner.build_dynamic_physical_control_transition_contracts = wrapped

    patch_owner(app_module)
    patch_owner(mcp_api)


def _install_mcp_tools(app_module: Any) -> None:
    current_factory = app_module.create_mcp_server
    if getattr(current_factory, "_dynamic_activation_v14_wrapper", False):
        return

    def wrapped_factory(*args: Any, **kwargs: Any):
        server = current_factory(*args, **kwargs)

        @server.tool(
            description=(
                "List append-only audited dynamic arm/activation metadata. Read-only; "
                "runtime quarantine remains enforced and no control authority is granted."
            )
        )
        async def dynamic_executable_profile_activation_events(
            latest_only: bool = True, limit: int = 1000,
        ) -> dict[str, Any]:
            bounded = max(1, min(int(limit), 5000))
            current_links, transition_states, _rows, _states = _current_context(app_module)
            rows = dynamic_activation_events(
                app_module.STORE.path, latest_only=bool(latest_only), limit=bounded
            )
            return build_dynamic_activation_ledger_view(
                rows, current_links, transition_states
            ).model_dump(mode="json")

        @server.tool(
            description=(
                "Return current link- and transition-bound dynamic arm/activation metadata. "
                "Read-only; stale evidence fails closed and no authority or device mutation occurs."
            )
        )
        async def dynamic_executable_profile_activation_state() -> dict[str, Any]:
            _links, _transitions, _rows, states = _current_context(app_module)
            rendered = sorted(
                (state.model_dump(mode="json") for state in states.values()),
                key=lambda item: item["profile_id"],
            )
            return {
                "state_count": len(rendered),
                "states": rendered,
                "metadata_only": True,
                "runtime_quarantine_enforced": True,
                "physical_control_transition_performed": False,
                "control_authority_granted": False,
                "device_mutation_performed": False,
            }

        return server

    wrapped_factory._dynamic_activation_v14_wrapper = True  # type: ignore[attr-defined]
    app_module.create_mcp_server = wrapped_factory


def _install_rest_routes(app_module: Any) -> None:
    if getattr(app_module.app.state, "dynamic_activation_v14_routes", False):
        return

    @app_module.app.get("/dynamic-executable-profile-activation-events")
    async def activation_events_endpoint(
        latest_only: bool = Query(default=True),
        limit: int = Query(default=1000, ge=1, le=5000),
    ) -> dict[str, Any]:
        current_links, transition_states, _rows, _states = _current_context(app_module)
        rows = dynamic_activation_events(
            app_module.STORE.path, latest_only=latest_only, limit=limit
        )
        return build_dynamic_activation_ledger_view(
            rows, current_links, transition_states
        ).model_dump(mode="json")

    @app_module.app.get("/dynamic-executable-profile-activation-state")
    async def activation_state_endpoint() -> dict[str, Any]:
        _links, _transitions, _rows, states = _current_context(app_module)
        rendered = sorted(
            (state.model_dump(mode="json") for state in states.values()),
            key=lambda item: item["profile_id"],
        )
        return {
            "state_count": len(rendered),
            "states": rendered,
            "metadata_only": True,
            "runtime_quarantine_enforced": True,
            "physical_control_transition_performed": False,
            "control_authority_granted": False,
            "device_mutation_performed": False,
        }

    @app_module.app.post(
        "/operator/dynamic-executable-profiles/{profile_id}/activation-state"
    )
    async def operator_activation_state_endpoint(
        profile_id: str,
        request_body: DynamicActivationRequest,
        request: Request,
        csrf_token: str | None = Header(
            default=None, alias=app_module.OPERATOR_CSRF_HEADER
        ),
    ) -> dict[str, Any]:
        app_module._require_operator_session(request, csrf_token)
        action = request_body.action
        current_links, transition_states, activation_rows, _states = _current_context(
            app_module
        )
        prior_event = latest_activation_state(activation_rows).get(profile_id)
        forward = action in {"arm_recorded", "activation_recorded"}

        if forward:
            link_event = current_links.get(profile_id)
            transition_state = transition_states.get(profile_id)
            if link_event is None or link_event.action != "linked" or link_event.event_id is None:
                raise HTTPException(
                    status_code=409,
                    detail="Dynamic executable profile is not currently linked.",
                )
            if transition_state is None:
                raise HTTPException(
                    status_code=409,
                    detail="Current physical-transition metadata is unavailable.",
                )
            raw_record = next(
                (
                    item for item in app_module.STORE.dynamic_executable_profiles(limit=5000)
                    if item.get("profile_id") == profile_id
                ),
                None,
            )
            if raw_record is None:
                raise HTTPException(
                    status_code=404,
                    detail="Dynamic executable profile record is missing.",
                )
            profile = SafeControlProfile.model_validate(raw_record["profile"])
        else:
            if prior_event is None:
                raise HTTPException(
                    status_code=409,
                    detail="No arm/activation metadata exists for this profile.",
                )
            link_event, transition_state = _historical_transition_state(
                app_module, prior_event
            )
            profile = prior_event.profile.model_copy(deep=True)

        readiness = await app_module._current_dynamic_executable_profile_readiness()
        safety = app_module._dynamic_execution_safety(readiness)
        provider_enabled = bool(
            safety["provider_executor_enabled_by_adapter"].get(
                profile.adapter_id, False
            )
        )
        note = str(request_body.note or "").strip() or None
        try:
            event = build_dynamic_activation_event(
                profile,
                link_event,
                transition_state,
                action=action,
                recorded_at=utcnow().isoformat(),
                physical_control_enabled=bool(safety["physical_control_enabled"]),
                control_scopes_empty=bool(safety["control_scopes_empty"]),
                operator_broker_enabled=bool(safety["operator_broker_enabled"]),
                operator_lease_active=bool(safety["operator_lease_active"]),
                control_credential_configured=bool(
                    safety["control_credential_configured"]
                ),
                provider_executor_enabled=provider_enabled,
                prior_event=prior_event,
                note=note,
            ).model_dump(mode="json")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        event_id = save_dynamic_activation_event(app_module.STORE.path, event)
        event["event_id"] = event_id
        _links, _transitions, _rows, states = _current_context(app_module)
        current_state = states.get(profile_id)
        await app_module.events.publish(
            "control.dynamic_activation_metadata_recorded",
            {
                "profile_id": profile_id,
                "event_id": event_id,
                "action": action,
                "link_event_id": event["link_event_id"],
                "transition_event_id": event["transition_event_id"],
            },
        )
        return {
            "event": event,
            "current_state": (
                current_state.model_dump(mode="json") if current_state else None
            ),
            "metadata_only": True,
            "runtime_quarantine_enforced": True,
            "physical_control_transition_performed": False,
            "physical_control_enabled": bool(safety["physical_control_enabled"]),
            "control_authority_granted": False,
            "device_mutation_performed": False,
        }

    app_module.app.state.dynamic_activation_v14_routes = True


def install_dynamic_activation_runtime(app_module: Any) -> None:
    """Install schema v14 and the non-authority-bearing activation metadata surface."""
    _install_store_initialization_hook(app_module)
    _patch_prerequisite_builders(app_module)
    _install_mcp_tools(app_module)
    _install_rest_routes(app_module)
