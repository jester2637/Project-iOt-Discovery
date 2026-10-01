from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Literal

from fastapi import Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .control_execution import has_control_executor
from .dynamic_execution_admission import (
    DynamicExecutionAdmissionEvent,
    latest_dynamic_execution_admission_events,
)
from .dynamic_execution_admission_runtime import (
    _execution_admission_context,
    dynamic_execution_admission_event,
)
from .dynamic_provider_write_authorization import (
    DynamicProviderWriteAuthorization,
    build_dynamic_provider_write_authorization,
    build_dynamic_provider_write_authorization_event,
    build_dynamic_provider_write_authorization_ledger_view,
    current_dynamic_provider_write_authorization_states,
    evaluate_dynamic_provider_write_authorization,
    latest_dynamic_provider_write_authorization_events,
)
from .models import utcnow


DYNAMIC_PROVIDER_WRITE_AUTHORIZATION_SCHEMA_VERSION = 21


class DynamicProviderWriteAuthorizationRequest(BaseModel):
    action: Literal[
        "provider_authorization_prepared",
        "provider_authorization_cleared",
    ]
    operation: str | None = Field(default=None, max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)
    note: str | None = Field(default=None, max_length=500)


class DynamicProviderWriteAuthorizationAssessmentRequest(BaseModel):
    operation: str = Field(min_length=1, max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)


def _connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path), timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


def ensure_dynamic_provider_write_authorization_schema(path: str | Path) -> None:
    """Apply additive v21 provider-write authorization preparation schema."""
    with _connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS dynamic_provider_write_authorization_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN (
                    'provider_authorization_prepared',
                    'provider_authorization_cleared'
                )),
                execution_admission_event_id INTEGER NOT NULL,
                execution_admission_evidence_fingerprint TEXT NOT NULL,
                scoped_grant_event_id INTEGER NOT NULL,
                scoped_session_event_id INTEGER NOT NULL,
                session_fingerprint TEXT NOT NULL,
                handoff_event_id INTEGER NOT NULL,
                grant_bridge_event_id INTEGER NOT NULL,
                authority_eligibility_event_id INTEGER NOT NULL,
                registration_evidence_fingerprint TEXT NOT NULL,
                activation_event_id INTEGER NOT NULL,
                link_event_id INTEGER NOT NULL,
                transition_event_id INTEGER NOT NULL,
                device_id TEXT NOT NULL,
                adapter_id TEXT NOT NULL,
                operation TEXT NOT NULL,
                intent_digest TEXT NOT NULL,
                authorization_fingerprint TEXT NOT NULL,
                evidence_fingerprint TEXT NOT NULL,
                event_json TEXT NOT NULL,
                UNIQUE(execution_admission_event_id, action),
                FOREIGN KEY(execution_admission_event_id)
                    REFERENCES dynamic_execution_admission_events(id),
                FOREIGN KEY(scoped_grant_event_id)
                    REFERENCES dynamic_scoped_grant_events(id),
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
            CREATE INDEX IF NOT EXISTS idx_dynamic_provider_write_auth_profile
                ON dynamic_provider_write_authorization_events(profile_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_provider_write_auth_intent
                ON dynamic_provider_write_authorization_events(intent_digest, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_provider_write_auth_adapter
                ON dynamic_provider_write_authorization_events(adapter_id, id DESC);
            """
        )
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
            (str(DYNAMIC_PROVIDER_WRITE_AUTHORIZATION_SCHEMA_VERSION),),
        )


def save_dynamic_provider_write_authorization_event(
    path: str | Path,
    event: dict[str, Any],
) -> int:
    with _connect(path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO dynamic_provider_write_authorization_events(
                recorded_at, profile_id, action,
                execution_admission_event_id,
                execution_admission_evidence_fingerprint,
                scoped_grant_event_id, scoped_session_event_id,
                session_fingerprint, handoff_event_id, grant_bridge_event_id,
                authority_eligibility_event_id, registration_evidence_fingerprint,
                activation_event_id, link_event_id, transition_event_id,
                device_id, adapter_id, operation, intent_digest,
                authorization_fingerprint, evidence_fingerprint, event_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["recorded_at"],
                event["profile_id"],
                event["action"],
                int(event["execution_admission_event_id"]),
                event["execution_admission_evidence_fingerprint"],
                int(event["scoped_grant_event_id"]),
                int(event["scoped_session_event_id"]),
                event["session_fingerprint"],
                int(event["handoff_event_id"]),
                int(event["grant_bridge_event_id"]),
                int(event["authority_eligibility_event_id"]),
                event["registration_evidence_fingerprint"],
                int(event["activation_event_id"]),
                int(event["link_event_id"]),
                int(event["transition_event_id"]),
                event["device_id"],
                event["adapter_id"],
                event["operation"],
                event["intent_digest"],
                event["authorization_fingerprint"],
                event["evidence_fingerprint"],
                json.dumps(event, sort_keys=True, separators=(",", ":")),
            ),
        )
        return int(cursor.lastrowid)


def dynamic_provider_write_authorization_events(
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
                FROM dynamic_provider_write_authorization_events e
                JOIN (
                    SELECT profile_id, MAX(id) AS max_id
                    FROM dynamic_provider_write_authorization_events
                    GROUP BY profile_id
                ) latest ON latest.max_id = e.id
                ORDER BY e.id DESC LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id, event_json FROM dynamic_provider_write_authorization_events ORDER BY id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
    rendered: list[dict[str, Any]] = []
    for row in rows:
        item = json.loads(row["event_json"])
        item["event_id"] = int(row["id"])
        rendered.append(item)
    return rendered


def dynamic_provider_write_authorization_event(
    path: str | Path,
    event_id: int,
) -> dict[str, Any] | None:
    with _connect(path) as connection:
        row = connection.execute(
            "SELECT id, event_json FROM dynamic_provider_write_authorization_events WHERE id = ?",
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
    if getattr(store_type, "_dynamic_provider_write_authorization_v21_hook", False):
        ensure_dynamic_provider_write_authorization_schema(app_module.STORE.path)
        return

    original_initialize = store_type._initialize

    def wrapped_initialize(self: Any) -> None:
        original_initialize(self)
        ensure_dynamic_provider_write_authorization_schema(self.path)

    store_type._initialize = wrapped_initialize  # type: ignore[method-assign]
    store_type._dynamic_provider_write_authorization_v21_hook = True  # type: ignore[attr-defined]
    persistence.SCHEMA_VERSION = DYNAMIC_PROVIDER_WRITE_AUTHORIZATION_SCHEMA_VERSION
    ensure_dynamic_provider_write_authorization_schema(app_module.STORE.path)


async def _provider_write_authorization_context(app_module: Any) -> dict[str, Any]:
    admission = await _execution_admission_context(app_module)
    rows = dynamic_provider_write_authorization_events(
        app_module.STORE.path, latest_only=False, limit=5000
    )
    states = current_dynamic_provider_write_authorization_states(rows)
    return {
        "admission": admission,
        "provider_rows": rows,
        "provider_states": states,
    }


def _latest_admission_for_profile(
    context: dict[str, Any],
    profile_id: str,
) -> DynamicExecutionAdmissionEvent | None:
    return latest_dynamic_execution_admission_events(
        context["admission"]["admission_rows"]
    ).get(profile_id)


def _assessment_for(
    context: dict[str, Any],
    profile_id: str,
    request: DynamicProviderWriteAuthorizationAssessmentRequest,
) -> dict[str, Any]:
    event = _latest_admission_for_profile(context, profile_id)
    if event is None:
        raise HTTPException(status_code=404, detail="v20 execution-admission receipt is unavailable.")
    return evaluate_dynamic_provider_write_authorization(
        event,
        operation=request.operation,
        parameters=request.parameters,
        provider_executor_implemented=has_control_executor(event.adapter_id),
    ).model_dump(mode="json")


def _render_state_response(states: dict[str, Any]) -> dict[str, Any]:
    rendered = sorted(
        (state.model_dump(mode="json") for state in states.values()),
        key=lambda item: item["profile_id"],
    )
    return {
        "state_count": len(rendered),
        "prepared_count": sum(bool(item["authorization_prepared"]) for item in rendered),
        "states": rendered,
        "historical_receipt_only": True,
        "generic_control_policy_reuse_allowed": False,
        "legacy_control_authorization_accepted": False,
        "dedicated_dynamic_authorization_required": True,
        "provider_gate_bypass_allowed": False,
        "provider_write_allowed": False,
        "execution_supported": False,
        "execution_authority_available": False,
        "control_authority_granted": False,
        "provider_write_performed": False,
        "device_mutation_performed": False,
    }


def _install_mcp_tools(app_module: Any) -> None:
    current_factory = app_module.create_mcp_server
    if getattr(current_factory, "_dynamic_provider_write_authorization_v21_wrapper", False):
        return

    def wrapped_factory(*args: Any, **kwargs: Any):
        server = current_factory(*args, **kwargs)

        @server.tool(
            description=(
                "List append-only v21 provider-write authorization preparation metadata. "
                "Read-only; no provider write authority or execution path is exposed."
            )
        )
        async def dynamic_executable_profile_provider_write_authorization_events(
            latest_only: bool = True,
            limit: int = 1000,
        ) -> dict[str, Any]:
            rows = dynamic_provider_write_authorization_events(
                app_module.STORE.path,
                latest_only=bool(latest_only),
                limit=max(1, min(int(limit), 5000)),
            )
            return build_dynamic_provider_write_authorization_ledger_view(rows).model_dump(mode="json")

        @server.tool(
            description=(
                "Return current v21 provider-write authorization preparation state. "
                "Read-only; provider writes remain forbidden."
            )
        )
        async def dynamic_executable_profile_provider_write_authorization_state() -> dict[str, Any]:
            context = await _provider_write_authorization_context(app_module)
            return _render_state_response(context["provider_states"])

        @server.tool(
            description=(
                "Assess exact v20 receipt binding and provider executor availability. "
                "Read-only; this does not authorize or perform a provider write."
            )
        )
        async def dynamic_executable_profile_provider_write_authorization_assessment(
            profile_id: str,
            operation: str,
            parameters: dict[str, Any],
        ) -> dict[str, Any]:
            context = await _provider_write_authorization_context(app_module)
            return _assessment_for(
                context,
                profile_id,
                DynamicProviderWriteAuthorizationAssessmentRequest(
                    operation=operation,
                    parameters=parameters,
                ),
            )

        return server

    wrapped_factory._dynamic_provider_write_authorization_v21_wrapper = True  # type: ignore[attr-defined]
    app_module.create_mcp_server = wrapped_factory


def _install_rest_routes(app_module: Any) -> None:
    if getattr(app_module.app.state, "dynamic_provider_write_authorization_v21_routes", False):
        return

    @app_module.app.get("/dynamic-executable-profile-provider-write-authorization-events")
    async def provider_write_authorization_events_endpoint(
        latest_only: bool = Query(default=True),
        limit: int = Query(default=1000, ge=1, le=5000),
    ) -> dict[str, Any]:
        rows = dynamic_provider_write_authorization_events(
            app_module.STORE.path, latest_only=latest_only, limit=limit
        )
        return build_dynamic_provider_write_authorization_ledger_view(rows).model_dump(mode="json")

    @app_module.app.get("/dynamic-executable-profile-provider-write-authorization-state")
    async def provider_write_authorization_state_endpoint() -> dict[str, Any]:
        context = await _provider_write_authorization_context(app_module)
        return _render_state_response(context["provider_states"])

    @app_module.app.post(
        "/dynamic-executable-profiles/{profile_id}/provider-write-authorization-assessment"
    )
    async def provider_write_authorization_assessment_endpoint(
        profile_id: str,
        request_body: DynamicProviderWriteAuthorizationAssessmentRequest,
    ) -> dict[str, Any]:
        context = await _provider_write_authorization_context(app_module)
        return _assessment_for(context, profile_id, request_body)

    @app_module.app.post(
        "/operator/dynamic-executable-profiles/{profile_id}/provider-write-authorization"
    )
    async def operator_provider_write_authorization_endpoint(
        profile_id: str,
        request_body: DynamicProviderWriteAuthorizationRequest,
        request: Request,
        csrf_token: str | None = Header(
            default=None, alias=app_module.OPERATOR_CSRF_HEADER
        ),
    ) -> dict[str, Any]:
        app_module._require_operator_session(request, csrf_token)
        context = await _provider_write_authorization_context(app_module)
        prior = latest_dynamic_provider_write_authorization_events(
            context["provider_rows"]
        ).get(profile_id)
        action = request_body.action
        note = str(request_body.note or "").strip() or None

        if action == "provider_authorization_prepared":
            admission_event = _latest_admission_for_profile(context, profile_id)
            if admission_event is None or admission_event.event_id is None:
                raise HTTPException(status_code=409, detail="v20 execution-admission receipt is unavailable.")
            operation = str(request_body.operation or "").strip()
            if not operation:
                raise HTTPException(status_code=422, detail="operation is required for preparation.")
            try:
                authorization = build_dynamic_provider_write_authorization(
                    admission_event,
                    operation=operation,
                    parameters=request_body.parameters,
                    provider_executor_implemented=has_control_executor(admission_event.adapter_id),
                )
                event = build_dynamic_provider_write_authorization_event(
                    admission_event,
                    authorization,
                    action=action,
                    recorded_at=utcnow().isoformat(),
                    prior_event=prior,
                    note=note,
                ).model_dump(mode="json")
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        else:
            if prior is None or not prior.authorization_prepared:
                raise HTTPException(status_code=409, detail="No prepared provider-write authorization exists to clear.")
            raw = dynamic_execution_admission_event(
                app_module.STORE.path,
                prior.execution_admission_event_id,
            )
            if raw is None:
                raise HTTPException(status_code=409, detail="Bound v20 execution-admission receipt is unavailable.")
            admission_event = DynamicExecutionAdmissionEvent.model_validate(raw)
            authorization = DynamicProviderWriteAuthorization(
                profile_id=prior.profile_id,
                execution_admission_event_id=prior.execution_admission_event_id,
                execution_admission_evidence_fingerprint=prior.execution_admission_evidence_fingerprint,
                scoped_grant_event_id=prior.scoped_grant_event_id,
                scoped_session_event_id=prior.scoped_session_event_id,
                device_id=prior.device_id,
                adapter_id=prior.adapter_id,
                operation=prior.operation,
                parameters=dict(prior.parameters),
                intent_digest=prior.intent_digest,
                provider_executor_implemented=True,
                exact_binding=True,
                authorization_prepared=True,
            )
            event = build_dynamic_provider_write_authorization_event(
                admission_event,
                authorization,
                action=action,
                recorded_at=utcnow().isoformat(),
                prior_event=prior,
                note=note,
            ).model_dump(mode="json")

        event_id = save_dynamic_provider_write_authorization_event(
            app_module.STORE.path,
            event,
        )
        event["event_id"] = event_id
        refreshed = await _provider_write_authorization_context(app_module)
        current_state = refreshed["provider_states"].get(profile_id)
        await app_module.events.publish(
            "control.dynamic_provider_write_authorization_metadata_recorded",
            {
                "profile_id": profile_id,
                "event_id": event_id,
                "action": action,
                "execution_admission_event_id": event["execution_admission_event_id"],
                "intent_digest": event["intent_digest"],
            },
        )
        return {
            "event": event,
            "current_state": (
                current_state.model_dump(mode="json") if current_state else None
            ),
            "historical_receipt_only": True,
            "generic_control_policy_reuse_allowed": False,
            "legacy_control_authorization_accepted": False,
            "dedicated_dynamic_authorization_required": True,
            "provider_gate_bypass_allowed": False,
            "provider_write_allowed": False,
            "execution_supported": False,
            "execution_authority_available": False,
            "control_authority_granted": False,
            "provider_write_performed": False,
            "device_mutation_performed": False,
        }

    app_module.app.state.dynamic_provider_write_authorization_v21_routes = True


def install_dynamic_provider_write_authorization_runtime(app_module: Any) -> None:
    """Install schema v21 non-executing provider-write authorization preparation."""
    _install_store_initialization_hook(app_module)
    _install_mcp_tools(app_module)
    _install_rest_routes(app_module)
