from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Literal

from fastapi import Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .dynamic_activation_runtime import (
    _current_context as activation_current_context,
    dynamic_activation_event,
    dynamic_activation_events,
)
from .dynamic_activation_state import DynamicActivationEvent
from .dynamic_authority_eligibility import (
    DynamicAuthorityEligibilityEvent,
    build_dynamic_authority_eligibility_event,
    build_dynamic_authority_eligibility_ledger_view,
    closed_authority_safety,
    current_authority_eligibility_states,
    latest_authority_eligibility_events,
)
from .dynamic_executable_profiles import DynamicExecutableProfileRecord
from .models import utcnow


DYNAMIC_AUTHORITY_SCHEMA_VERSION = 15


class DynamicAuthorityEligibilityRequest(BaseModel):
    action: Literal["eligibility_recorded", "eligibility_cleared"]
    note: str | None = Field(default=None, max_length=500)


def _connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path), timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


def ensure_dynamic_authority_schema(path: str | Path) -> None:
    """Apply the additive v15 authority-eligibility ledger migration."""
    with _connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS dynamic_authority_eligibility_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN (
                    'eligibility_recorded', 'eligibility_cleared'
                )),
                registration_contract_id TEXT NOT NULL,
                registration_evidence_fingerprint TEXT NOT NULL,
                activation_event_id INTEGER NOT NULL,
                activation_evidence_fingerprint TEXT NOT NULL,
                link_event_id INTEGER NOT NULL,
                transition_event_id INTEGER NOT NULL,
                evidence_fingerprint TEXT NOT NULL,
                event_json TEXT NOT NULL,
                FOREIGN KEY(activation_event_id) REFERENCES dynamic_activation_events(id),
                FOREIGN KEY(link_event_id) REFERENCES dynamic_execution_link_events(id),
                FOREIGN KEY(transition_event_id) REFERENCES dynamic_physical_transition_events(id)
            );
            CREATE INDEX IF NOT EXISTS idx_dynamic_authority_profile
                ON dynamic_authority_eligibility_events(profile_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_authority_activation
                ON dynamic_authority_eligibility_events(activation_event_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_authority_registration
                ON dynamic_authority_eligibility_events(registration_contract_id, id DESC);
            """
        )
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
            (str(DYNAMIC_AUTHORITY_SCHEMA_VERSION),),
        )


def save_dynamic_authority_eligibility_event(
    path: str | Path,
    event: dict[str, Any],
) -> int:
    with _connect(path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO dynamic_authority_eligibility_events(
                recorded_at, profile_id, action, registration_contract_id,
                registration_evidence_fingerprint, activation_event_id,
                activation_evidence_fingerprint, link_event_id, transition_event_id,
                evidence_fingerprint, event_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["recorded_at"],
                event["profile_id"],
                event["action"],
                event["registration_contract_id"],
                event["registration_evidence_fingerprint"],
                int(event["activation_event_id"]),
                event["activation_evidence_fingerprint"],
                int(event["link_event_id"]),
                int(event["transition_event_id"]),
                event["evidence_fingerprint"],
                json.dumps(event, sort_keys=True, separators=(",", ":")),
            ),
        )
        return int(cursor.lastrowid)


def dynamic_authority_eligibility_events(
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
                FROM dynamic_authority_eligibility_events e
                JOIN (
                    SELECT profile_id, MAX(id) AS max_id
                    FROM dynamic_authority_eligibility_events GROUP BY profile_id
                ) latest ON latest.max_id = e.id
                ORDER BY e.id DESC LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id, event_json FROM dynamic_authority_eligibility_events ORDER BY id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
    rendered: list[dict[str, Any]] = []
    for row in rows:
        item = json.loads(row["event_json"])
        item["event_id"] = int(row["id"])
        rendered.append(item)
    return rendered


def dynamic_authority_eligibility_event(
    path: str | Path,
    event_id: int,
) -> dict[str, Any] | None:
    with _connect(path) as connection:
        row = connection.execute(
            "SELECT id, event_json FROM dynamic_authority_eligibility_events WHERE id = ?",
            (int(event_id),),
        ).fetchone()
    if row is None:
        return None
    item = json.loads(row["event_json"])
    item["event_id"] = int(row["id"])
    return item


def _install_store_initialization_hook(app_module: Any) -> None:
    """Keep future SQLiteStore instances on v15 after the v14 runtime hook."""
    from . import persistence

    store_type = persistence.SQLiteStore
    if getattr(store_type, "_dynamic_authority_v15_hook", False):
        ensure_dynamic_authority_schema(app_module.STORE.path)
        return

    original_initialize = store_type._initialize

    def wrapped_initialize(self: Any) -> None:
        original_initialize(self)
        ensure_dynamic_authority_schema(self.path)

    store_type._initialize = wrapped_initialize  # type: ignore[method-assign]
    store_type._dynamic_authority_v15_hook = True  # type: ignore[attr-defined]
    persistence.SCHEMA_VERSION = DYNAMIC_AUTHORITY_SCHEMA_VERSION
    ensure_dynamic_authority_schema(app_module.STORE.path)


def _records(app_module: Any) -> dict[str, DynamicExecutableProfileRecord]:
    rendered: dict[str, DynamicExecutableProfileRecord] = {}
    for raw in app_module.STORE.dynamic_executable_profiles(limit=5000):
        record = DynamicExecutableProfileRecord.model_validate(raw)
        rendered[record.profile_id] = record
    return rendered


def _activation_event_map(rows: list[dict[str, Any]]) -> dict[int, DynamicActivationEvent]:
    rendered: dict[int, DynamicActivationEvent] = {}
    for raw in rows:
        event = DynamicActivationEvent.model_validate(raw)
        if event.event_id is not None:
            rendered[int(event.event_id)] = event
    return rendered


def _safety_snapshot_for_record(
    safety: dict[str, Any],
    record: DynamicExecutableProfileRecord,
) -> dict[str, bool]:
    return {
        "physical_control_enabled": bool(safety["physical_control_enabled"]),
        "control_scopes_empty": bool(safety["control_scopes_empty"]),
        "operator_broker_enabled": bool(safety["operator_broker_enabled"]),
        "operator_lease_active": bool(safety["operator_lease_active"]),
        "control_credential_configured": bool(safety["control_credential_configured"]),
        "provider_executor_enabled": bool(
            safety["provider_executor_enabled_by_adapter"].get(record.profile.adapter_id, False)
        ),
    }


async def _authority_context(app_module: Any) -> dict[str, Any]:
    _links, _transitions, activation_rows, activation_states = activation_current_context(
        app_module
    )
    records = _records(app_module)
    activation_events_by_id = _activation_event_map(activation_rows)
    readiness = await app_module._current_dynamic_executable_profile_readiness()
    readiness_current = {item.profile_id: bool(item.current) for item in readiness.profiles}
    safety = app_module._dynamic_execution_safety(readiness)
    safety_closed: dict[str, bool] = {}
    for profile_id, record in records.items():
        snapshot = _safety_snapshot_for_record(safety, record)
        safety_closed[profile_id] = closed_authority_safety(**snapshot)
    eligibility_rows = dynamic_authority_eligibility_events(
        app_module.STORE.path, latest_only=False, limit=5000
    )
    states = current_authority_eligibility_states(
        eligibility_rows,
        records,
        activation_events_by_id,
        activation_states,
        readiness_current,
        safety_closed,
    )
    return {
        "records": records,
        "activation_rows": activation_rows,
        "activation_events": activation_events_by_id,
        "activation_states": activation_states,
        "readiness": readiness,
        "readiness_current": readiness_current,
        "safety": safety,
        "safety_closed": safety_closed,
        "eligibility_rows": eligibility_rows,
        "eligibility_states": states,
    }


def _render_state_response(states: dict[str, Any]) -> dict[str, Any]:
    rendered = sorted(
        (state.model_dump(mode="json") for state in states.values()),
        key=lambda item: item["profile_id"],
    )
    return {
        "state_count": len(rendered),
        "eligible_profile_count": sum(bool(item["eligibility_recorded"]) for item in rendered),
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
    if getattr(current_factory, "_dynamic_authority_v15_wrapper", False):
        return

    def wrapped_factory(*args: Any, **kwargs: Any):
        server = current_factory(*args, **kwargs)

        @server.tool(
            description=(
                "List append-only dynamic authority-eligibility metadata. Read-only; "
                "eligibility does not issue grants or permit device mutation."
            )
        )
        async def dynamic_executable_profile_authority_eligibility_events(
            latest_only: bool = True,
            limit: int = 1000,
        ) -> dict[str, Any]:
            context = await _authority_context(app_module)
            rows = dynamic_authority_eligibility_events(
                app_module.STORE.path,
                latest_only=bool(latest_only),
                limit=max(1, min(int(limit), 5000)),
            )
            return build_dynamic_authority_eligibility_ledger_view(
                rows,
                context["records"],
                context["activation_events"],
                context["activation_states"],
                context["readiness_current"],
                context["safety_closed"],
            ).model_dump(mode="json")

        @server.tool(
            description=(
                "Return current dynamic authority eligibility. Read-only; stale registration, "
                "activation, readiness, or safety evidence fails closed."
            )
        )
        async def dynamic_executable_profile_authority_eligibility_state() -> dict[str, Any]:
            context = await _authority_context(app_module)
            return _render_state_response(context["eligibility_states"])

        return server

    wrapped_factory._dynamic_authority_v15_wrapper = True  # type: ignore[attr-defined]
    app_module.create_mcp_server = wrapped_factory


def _install_rest_routes(app_module: Any) -> None:
    if getattr(app_module.app.state, "dynamic_authority_v15_routes", False):
        return

    @app_module.app.get("/dynamic-executable-profile-authority-eligibility-events")
    async def authority_eligibility_events_endpoint(
        latest_only: bool = Query(default=True),
        limit: int = Query(default=1000, ge=1, le=5000),
    ) -> dict[str, Any]:
        context = await _authority_context(app_module)
        rows = dynamic_authority_eligibility_events(
            app_module.STORE.path, latest_only=latest_only, limit=limit
        )
        return build_dynamic_authority_eligibility_ledger_view(
            rows,
            context["records"],
            context["activation_events"],
            context["activation_states"],
            context["readiness_current"],
            context["safety_closed"],
        ).model_dump(mode="json")

    @app_module.app.get("/dynamic-executable-profile-authority-eligibility-state")
    async def authority_eligibility_state_endpoint() -> dict[str, Any]:
        context = await _authority_context(app_module)
        return _render_state_response(context["eligibility_states"])

    @app_module.app.post(
        "/operator/dynamic-executable-profiles/{profile_id}/authority-eligibility"
    )
    async def operator_authority_eligibility_endpoint(
        profile_id: str,
        request_body: DynamicAuthorityEligibilityRequest,
        request: Request,
        csrf_token: str | None = Header(
            default=None, alias=app_module.OPERATOR_CSRF_HEADER
        ),
    ) -> dict[str, Any]:
        app_module._require_operator_session(request, csrf_token)
        context = await _authority_context(app_module)
        prior_event = latest_authority_eligibility_events(
            context["eligibility_rows"]
        ).get(profile_id)
        action = request_body.action

        if action == "eligibility_recorded":
            record = context["records"].get(profile_id)
            if record is None:
                raise HTTPException(status_code=404, detail="Dynamic executable profile is missing.")
            activation_state = context["activation_states"].get(profile_id)
            if activation_state is None or activation_state.event_id is None:
                raise HTTPException(
                    status_code=409,
                    detail="Current activation state is unavailable.",
                )
            activation_event = context["activation_events"].get(int(activation_state.event_id))
            if activation_event is None:
                raise HTTPException(
                    status_code=409,
                    detail="Current activation evidence is unavailable.",
                )
            readiness_current = bool(context["readiness_current"].get(profile_id, False))
        else:
            if prior_event is None or not prior_event.eligibility_recorded:
                raise HTTPException(
                    status_code=409,
                    detail="No authority-eligibility metadata exists to clear.",
                )
            record = prior_event.record.model_copy(deep=True)
            raw_activation = dynamic_activation_event(
                app_module.STORE.path, prior_event.activation_event_id
            )
            if raw_activation is None:
                raise HTTPException(
                    status_code=409,
                    detail="Bound activation evidence is unavailable for eligibility audit closure.",
                )
            activation_event = DynamicActivationEvent.model_validate(raw_activation)
            activation_state = None
            readiness_current = bool(context["readiness_current"].get(profile_id, False))

        safety_snapshot = _safety_snapshot_for_record(context["safety"], record)
        note = str(request_body.note or "").strip() or None
        try:
            event = build_dynamic_authority_eligibility_event(
                record,
                activation_event,
                activation_state,
                action=action,
                recorded_at=utcnow().isoformat(),
                profile_readiness_current=readiness_current,
                prior_event=prior_event,
                note=note,
                **safety_snapshot,
            ).model_dump(mode="json")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        event_id = save_dynamic_authority_eligibility_event(app_module.STORE.path, event)
        event["event_id"] = event_id
        updated = await _authority_context(app_module)
        current_state = updated["eligibility_states"].get(profile_id)
        await app_module.events.publish(
            "control.dynamic_authority_eligibility_metadata_recorded",
            {
                "profile_id": profile_id,
                "event_id": event_id,
                "action": action,
                "activation_event_id": event["activation_event_id"],
                "registration_contract_id": event["registration_contract_id"],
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

    app_module.app.state.dynamic_authority_v15_routes = True


def install_dynamic_authority_runtime(app_module: Any) -> None:
    """Install schema v15 and non-authority-bearing dynamic eligibility surfaces."""
    _install_store_initialization_hook(app_module)
    _install_mcp_tools(app_module)
    _install_rest_routes(app_module)
