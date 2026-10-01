from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .dynamic_execution_admission import (
    DynamicExecutionAdmissionEvent,
    build_dynamic_execution_admission_event,
    build_dynamic_execution_admission_ledger_view,
    current_dynamic_execution_admission_states,
    evaluate_dynamic_execution_admission,
)
from .dynamic_scoped_grant import DynamicScopedGrantEvent, latest_dynamic_scoped_grant_events
from .dynamic_scoped_grant_runtime import SCOPED_GRANT_TOKENS, _scoped_grant_context
from .models import utcnow


DYNAMIC_EXECUTION_ADMISSION_SCHEMA_VERSION = 20
SCOPED_GRANT_HEADER = "X-iOt-Scoped-Grant"


class DynamicExecutionAdmissionRequest(BaseModel):
    operation: str = Field(min_length=1, max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)
    note: str | None = Field(default=None, max_length=500)


class DynamicExecutionAdmissionAssessmentRequest(BaseModel):
    operation: str = Field(min_length=1, max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)


def _connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path), timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


def ensure_dynamic_execution_admission_schema(path: str | Path) -> None:
    """Apply the additive v20 non-mutating execution-admission migration."""
    with _connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS dynamic_execution_admission_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action = 'execution_admitted'),
                scoped_grant_event_id INTEGER NOT NULL UNIQUE,
                scoped_grant_evidence_fingerprint TEXT NOT NULL,
                scoped_session_event_id INTEGER NOT NULL,
                session_fingerprint TEXT NOT NULL,
                handoff_event_id INTEGER NOT NULL,
                grant_bridge_event_id INTEGER NOT NULL,
                authority_eligibility_event_id INTEGER NOT NULL,
                registration_evidence_fingerprint TEXT NOT NULL,
                activation_event_id INTEGER NOT NULL,
                link_event_id INTEGER NOT NULL,
                transition_event_id INTEGER NOT NULL,
                command_purpose TEXT NOT NULL CHECK(command_purpose = 'target'),
                operation TEXT NOT NULL,
                intent_digest TEXT NOT NULL,
                token_digest TEXT NOT NULL,
                grant_expires_at TEXT NOT NULL,
                evidence_fingerprint TEXT NOT NULL,
                event_json TEXT NOT NULL,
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
            CREATE INDEX IF NOT EXISTS idx_dynamic_execution_admission_profile
                ON dynamic_execution_admission_events(profile_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_execution_admission_intent
                ON dynamic_execution_admission_events(intent_digest, id DESC);
            CREATE INDEX IF NOT EXISTS idx_dynamic_execution_admission_token
                ON dynamic_execution_admission_events(token_digest, id DESC);
            """
        )
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
            (str(DYNAMIC_EXECUTION_ADMISSION_SCHEMA_VERSION),),
        )


def save_dynamic_execution_admission_event(path: str | Path, event: dict[str, Any]) -> int:
    if "grant" in event or "token" in event:
        raise ValueError("Raw scoped-grant material must never be persisted in execution admission.")
    with _connect(path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO dynamic_execution_admission_events(
                recorded_at, profile_id, action,
                scoped_grant_event_id, scoped_grant_evidence_fingerprint,
                scoped_session_event_id, session_fingerprint,
                handoff_event_id, grant_bridge_event_id,
                authority_eligibility_event_id, registration_evidence_fingerprint,
                activation_event_id, link_event_id, transition_event_id,
                command_purpose, operation, intent_digest, token_digest,
                grant_expires_at, evidence_fingerprint, event_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["recorded_at"],
                event["profile_id"],
                event["action"],
                int(event["scoped_grant_event_id"]),
                event["scoped_grant_evidence_fingerprint"],
                int(event["scoped_session_event_id"]),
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
                event["grant_expires_at"],
                event["evidence_fingerprint"],
                json.dumps(event, sort_keys=True, separators=(",", ":")),
            ),
        )
        return int(cursor.lastrowid)


def dynamic_execution_admission_events(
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
                FROM dynamic_execution_admission_events e
                JOIN (
                    SELECT profile_id, MAX(id) AS max_id
                    FROM dynamic_execution_admission_events GROUP BY profile_id
                ) latest ON latest.max_id = e.id
                ORDER BY e.id DESC LIMIT ?
                """,
                (bounded,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id, event_json FROM dynamic_execution_admission_events ORDER BY id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
    rendered: list[dict[str, Any]] = []
    for row in rows:
        item = json.loads(row["event_json"])
        item["event_id"] = int(row["id"])
        rendered.append(item)
    return rendered


def dynamic_execution_admission_event(path: str | Path, event_id: int) -> dict[str, Any] | None:
    with _connect(path) as connection:
        row = connection.execute(
            "SELECT id, event_json FROM dynamic_execution_admission_events WHERE id = ?",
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
    if getattr(store_type, "_dynamic_execution_admission_v20_hook", False):
        ensure_dynamic_execution_admission_schema(app_module.STORE.path)
        return

    original_initialize = store_type._initialize

    def wrapped_initialize(self: Any) -> None:
        original_initialize(self)
        ensure_dynamic_execution_admission_schema(self.path)

    store_type._initialize = wrapped_initialize  # type: ignore[method-assign]
    store_type._dynamic_execution_admission_v20_hook = True  # type: ignore[attr-defined]
    persistence.SCHEMA_VERSION = DYNAMIC_EXECUTION_ADMISSION_SCHEMA_VERSION
    ensure_dynamic_execution_admission_schema(app_module.STORE.path)


async def _execution_admission_context(app_module: Any) -> dict[str, Any]:
    grant = await _scoped_grant_context(app_module)
    rows = dynamic_execution_admission_events(
        app_module.STORE.path, latest_only=False, limit=5000
    )
    states = current_dynamic_execution_admission_states(rows)
    return {
        "grant": grant,
        "admission_rows": rows,
        "admission_states": states,
    }


def _latest_grant_for_profile(context: dict[str, Any], profile_id: str) -> DynamicScopedGrantEvent | None:
    return latest_dynamic_scoped_grant_events(
        context["grant"]["grant_rows"]
    ).get(profile_id)


def _assessment_for(
    context: dict[str, Any],
    profile_id: str,
    request: DynamicExecutionAdmissionAssessmentRequest,
) -> dict[str, Any]:
    event = _latest_grant_for_profile(context, profile_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Scoped-grant metadata is unavailable.")
    state = context["grant"]["grant_states"].get(profile_id)
    return evaluate_dynamic_execution_admission(
        event,
        state,
        operation=request.operation,
        parameters=request.parameters,
    ).model_dump(mode="json")


def _render_state_response(states: dict[str, Any]) -> dict[str, Any]:
    rendered = sorted(
        (state.model_dump(mode="json") for state in states.values()),
        key=lambda item: item["profile_id"],
    )
    return {
        "state_count": len(rendered),
        "decision_count": sum(bool(item["decision_recorded"]) for item in rendered),
        "states": rendered,
        "one_receipt_per_grant": True,
        "grant_token_consumed": True,
        "token_replay_blocked": True,
        "raw_token_persisted": False,
        "read_only_decision": True,
        "execution_supported": False,
        "provider_write_allowed": False,
        "provider_write_performed": False,
        "execution_authority_available": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


def _install_mcp_tools(app_module: Any) -> None:
    current_factory = app_module.create_mcp_server
    if getattr(current_factory, "_dynamic_execution_admission_v20_wrapper", False):
        return

    def wrapped_factory(*args: Any, **kwargs: Any):
        server = current_factory(*args, **kwargs)

        @server.tool(
            description=(
                "List append-only v20 execution-admission receipts. Read-only; "
                "receipts contain no raw grant token and cannot authorize device writes."
            )
        )
        async def dynamic_executable_profile_execution_admission_events(
            latest_only: bool = True,
            limit: int = 1000,
        ) -> dict[str, Any]:
            rows = dynamic_execution_admission_events(
                app_module.STORE.path,
                latest_only=bool(latest_only),
                limit=max(1, min(int(limit), 5000)),
            )
            return build_dynamic_execution_admission_ledger_view(rows).model_dump(mode="json")

        @server.tool(
            description=(
                "Return current v20 execution-admission receipt state. Read-only; "
                "execution and provider writes remain unsupported."
            )
        )
        async def dynamic_executable_profile_execution_admission_state() -> dict[str, Any]:
            context = await _execution_admission_context(app_module)
            return _render_state_response(context["admission_states"])

        @server.tool(
            description=(
                "Assess whether one exact target command is ready to redeem its v19 scoped grant. "
                "Read-only; no token is consumed and no command is executed."
            )
        )
        async def dynamic_executable_profile_execution_admission_assessment(
            profile_id: str,
            operation: str,
            parameters: dict[str, Any],
        ) -> dict[str, Any]:
            context = await _execution_admission_context(app_module)
            return _assessment_for(
                context,
                profile_id,
                DynamicExecutionAdmissionAssessmentRequest(
                    operation=operation,
                    parameters=parameters,
                ),
            )

        return server

    wrapped_factory._dynamic_execution_admission_v20_wrapper = True  # type: ignore[attr-defined]
    app_module.create_mcp_server = wrapped_factory


def _install_rest_routes(app_module: Any) -> None:
    if getattr(app_module.app.state, "dynamic_execution_admission_v20_routes", False):
        return

    @app_module.app.get("/dynamic-executable-profile-execution-admission-events")
    async def execution_admission_events_endpoint(
        latest_only: bool = Query(default=True),
        limit: int = Query(default=1000, ge=1, le=5000),
    ) -> dict[str, Any]:
        rows = dynamic_execution_admission_events(
            app_module.STORE.path, latest_only=latest_only, limit=limit
        )
        return build_dynamic_execution_admission_ledger_view(rows).model_dump(mode="json")

    @app_module.app.get("/dynamic-executable-profile-execution-admission-state")
    async def execution_admission_state_endpoint() -> dict[str, Any]:
        context = await _execution_admission_context(app_module)
        return _render_state_response(context["admission_states"])

    @app_module.app.post(
        "/dynamic-executable-profiles/{profile_id}/execution-admission-assessment"
    )
    async def execution_admission_assessment_endpoint(
        profile_id: str,
        request_body: DynamicExecutionAdmissionAssessmentRequest,
    ) -> dict[str, Any]:
        context = await _execution_admission_context(app_module)
        return _assessment_for(context, profile_id, request_body)

    @app_module.app.post(
        "/operator/dynamic-executable-profiles/{profile_id}/execution-admission"
    )
    async def operator_execution_admission_endpoint(
        profile_id: str,
        request_body: DynamicExecutionAdmissionRequest,
        request: Request,
        scoped_grant: str | None = Header(default=None, alias=SCOPED_GRANT_HEADER),
        csrf_token: str | None = Header(
            default=None, alias=app_module.OPERATOR_CSRF_HEADER
        ),
    ) -> dict[str, Any]:
        app_module._require_operator_session(request, csrf_token)
        if not scoped_grant:
            raise HTTPException(status_code=401, detail=f"{SCOPED_GRANT_HEADER} is required.")

        context = await _execution_admission_context(app_module)
        grant_event = _latest_grant_for_profile(context, profile_id)
        if grant_event is None or grant_event.event_id is None:
            raise HTTPException(status_code=409, detail="Issued v19 scoped-grant evidence is unavailable.")
        grant_state = context["grant"]["grant_states"].get(profile_id)
        assessment = evaluate_dynamic_execution_admission(
            grant_event,
            grant_state,
            operation=request_body.operation,
            parameters=request_body.parameters,
        )
        if not assessment.redemption_ready:
            raise HTTPException(status_code=409, detail="; ".join(assessment.blockers))

        token_digest = SCOPED_GRANT_TOKENS.digest(scoped_grant)
        if token_digest != grant_event.token_digest:
            raise HTTPException(status_code=403, detail="Scoped grant token does not match issued grant evidence.")

        consumed = SCOPED_GRANT_TOKENS.consume(
            scoped_grant,
            profile_id=profile_id,
            scoped_session_event_id=grant_event.scoped_session_event_id,
            intent_digest=grant_event.intent_digest,
        )
        if not consumed:
            raise HTTPException(status_code=409, detail="Scoped grant is expired, invalid, or already consumed.")

        recorded_at = utcnow().isoformat()
        try:
            event = build_dynamic_execution_admission_event(
                grant_event,
                grant_state,
                operation=request_body.operation,
                parameters=request_body.parameters,
                recorded_at=recorded_at,
                token_digest=token_digest,
                token_consumed=True,
                note=str(request_body.note or "").strip() or None,
            ).model_dump(mode="json")
            event_id = save_dynamic_execution_admission_event(
                app_module.STORE.path,
                event,
            )
        except Exception as exc:
            # Token consumption is intentionally irreversible. Persistence failure therefore
            # leaves the system fail-closed rather than reconstituting bearer authority.
            raise HTTPException(
                status_code=500,
                detail=(
                    "Scoped grant was consumed but execution-admission receipt persistence failed: "
                    f"{type(exc).__name__}: {exc}"
                ),
            ) from exc

        event["event_id"] = event_id
        await app_module.events.publish(
            "control.dynamic_execution_admission_recorded",
            {
                "profile_id": profile_id,
                "event_id": event_id,
                "scoped_grant_event_id": event["scoped_grant_event_id"],
                "scoped_session_event_id": event["scoped_session_event_id"],
                "intent_digest": event["intent_digest"],
            },
        )

        refreshed = await _execution_admission_context(app_module)
        admission_state = refreshed["admission_states"].get(profile_id)
        grant_after = refreshed["grant"]["grant_states"].get(profile_id)
        return {
            "event": event,
            "current_state": (
                admission_state.model_dump(mode="json") if admission_state else None
            ),
            "grant_after_redemption": (
                grant_after.model_dump(mode="json") if grant_after else None
            ),
            "grant_token_consumed": True,
            "token_replay_blocked": True,
            "raw_token_persisted": False,
            "read_only_decision": True,
            "execution_supported": False,
            "provider_write_allowed": False,
            "provider_write_performed": False,
            "execution_authority_available": False,
            "control_authority_granted": False,
            "device_mutation_performed": False,
        }

    app_module.app.state.dynamic_execution_admission_v20_routes = True


def install_dynamic_execution_admission_runtime(app_module: Any) -> None:
    """Install schema v20 and non-mutating single-use execution admission."""
    _install_store_initialization_hook(app_module)
    _install_mcp_tools(app_module)
    _install_rest_routes(app_module)
