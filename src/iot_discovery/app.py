from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .capabilities import build_capability_contract
from .command_planners import command_planner_catalog
from .registry_integrity import registry_integrity_report
from .device_identity_integrity import device_identity_integrity_report
from .discovery_registry import (
    discovery_source_catalog,
    discovery_source_names,
    run_discovery_source,
)
from .adapter_runtime import adapter_runtime_catalog
from .adapter_probes import probe_device_adapters
from .kasa_runtime import KasaCredentialsNotConfigured, KasaReadFailure, current_kasa_credential_status
from .lg_webos_runtime import current_lg_webos_credential_status
from .kasa_reconcile import reconcile_kasa_metadata
from .live_state import LiveStateStore
from .control_policy import current_control_policy
from .state_providers import (
    StateProviderNotImplemented,
    read_state_provider,
    state_provider_catalog,
    supports_state_provider,
)
from .control_authorization import evaluate_control_authorization
from .control_grants import ControlGrantStore, control_grant_ttl_seconds
from .control_execution import (
    ControlExecutorNotImplemented,
    control_executor_catalog,
    control_executor_enabled,
    execute_control_command,
)
from .commands import plan_device_command
from .quick_control import (
    QUICK_STATE_KEYS, describe_quick_controls, quick_control_authorization, quick_control_blockers,
)
from .areas import build_area_inventory
from .ford_lightning import SAMPLE_INFO, LightningService, normalize_telemetry, sample_telemetry
from .camera_inventory import build_camera_inventory
from .camera_access import build_camera_access_inventory
from .camera_access_verification import verify_camera_access as run_camera_access_verification
from .camera_protocol_verification import verify_camera_protocols as run_camera_protocol_verification
from .camera_credentials import (
    CameraCredentialsNotConfigured,
    camera_credentials,
    current_camera_credential_status,
)
from .onvif_media_metadata import discover_onvif_media_metadata
from .rtsp_sdp_metadata import discover_rtsp_sdp_metadata
from .camera_stream_readiness import camera_stream_readiness, current_gstreamer_backend_status
from .camera_stream_engine import current_stream_engine_status
from .camera_stream_authorization import (
    CAMERA_STREAM_PERMIT_HEADER,
    CameraStreamPermitStore,
    build_stream_execution_intent,
    current_stream_execution_policy,
    require_stream_execution_policy,
    require_stream_playback_policy,
)
from .camera_stream_execution import (
    build_camera_stream_session_spec,
    execute_bounded_camera_stream,
)
from .control_review import build_control_review_queue
from .control_review_decisions import (
    candidate_review_evidence, candidate_review_fingerprint, decorate_control_review_queue,
)
from .control_profile_proposals import build_reviewed_profile_proposals
from .control_target_contracts import build_proposal_target_contracts, validate_proposal_target
from .inactive_control_profiles import (
    inactive_profile_id, render_inactive_profile_record, validate_inactive_profile_registration,
)
from .inactive_profile_readiness import assess_inactive_profile_readiness
from .activation_prerequisites import build_activation_prerequisite_contracts
from .promotion_proposals import build_executable_profile_promotion_proposals
from .promotion_records import build_inert_promotion_record, render_inert_promotion_record
from .promotion_record_readiness import assess_inert_promotion_record_readiness
from .executable_profile_registration import build_executable_profile_registration_contracts
from .runtime_baseline_binding import bind_executable_profile_runtime_baselines
from .dynamic_executable_profiles import (
    build_dynamic_executable_profile_record, build_dynamic_executable_profile_registry_view,
)
from .dynamic_profile_readiness import assess_dynamic_executable_profile_readiness
from .dynamic_execution_link_contract import build_dynamic_execution_link_contracts
from .dynamic_execution_links import (
    build_dynamic_execution_link_event, build_dynamic_execution_link_ledger_view,
    latest_link_state,
)
from .dynamic_link_reconciliation import assess_dynamic_link_reconciliation
from .dynamic_execution_lifecycle import build_dynamic_execution_lifecycle
from .dynamic_physical_control_prerequisites import build_dynamic_physical_control_transition_contracts
from .dynamic_physical_control_authorization import (
    build_dynamic_physical_control_transition_event,
    build_dynamic_physical_control_transition_ledger_view,
    current_transition_states, latest_transition_state,
)
from .activation_decisions import activation_decision_evidence, activation_decision_fingerprint
from .observation_retention import RetentionPolicy, daily_summaries, retention_loop, storage_status
from .control_catalog import build_device_control_catalog, build_fleet_control_inventory
from .control_readiness import assess_control_readiness
from .control_sessions import (
    SafeControlProfile, build_safe_control_session, clear_linked_safe_control_profiles,
    link_safe_control_profile, linked_safe_control_profile_ids, safe_control_profile,
    safe_control_profile_catalog, state_command, unlink_safe_control_profile,
)
from .auth import authorize
from .unified_inventory import (
    enabled as unified_inventory_enabled,
    configured_storage as unified_inventory_storage,
    read_ha_registries,
    build_unified_inventory,
)
from .operator_sessions import (
    COOKIE_NAME as OPERATOR_COOKIE_NAME, CSRF_HEADER as OPERATOR_CSRF_HEADER,
    OperatorSessionError, OperatorSessionManager, current_operator_session_policy,
)
from .operator_control import (
    OPERATOR_CONFIRMATION_HEADER, OperatorControlConfirmationStore,
    broker_control_authorization, current_operator_control_lease,
    current_operator_control_policy, evaluate_operator_control_authorization,
    operator_confirmation_ttl_seconds, safe_control_session_fingerprint,
)
from .events import EventBroker
from .identity_links import find_identity_candidates
from .models import DeviceRecord, Observation, utcnow
from .persistence import SQLiteStore
from .registry import DeviceRegistry
from .mcp_api import create_mcp_server
from .vehicle_mcp import VehicleMCPGateway, create_vehicle_mcp_server

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = Path(os.environ.get("IOT_DISCOVERY_DATA_DIR", "data"))
SCAN_INTERVAL = float(os.environ.get("IOT_DISCOVERY_SCAN_INTERVAL", "60"))
AUTO_DISCOVERY = os.environ.get("IOT_DISCOVERY_AUTO_SCAN", "1") != "0"
KASA_METADATA_RECONCILE = os.environ.get("IOT_DISCOVERY_KASA_METADATA_RECONCILE", "1") != "0"
KASA_METADATA_REFRESH_INTERVAL = max(300.0, float(os.environ.get("IOT_DISCOVERY_KASA_METADATA_REFRESH_INTERVAL", "900")))
LIVE_STATE_AUTO_REFRESH = os.environ.get("IOT_DISCOVERY_LIVE_STATE_AUTO_REFRESH", "1") != "0"
LIVE_STATE_REFRESH_INTERVAL = max(30.0, float(os.environ.get("IOT_DISCOVERY_LIVE_STATE_REFRESH_INTERVAL", "120")))
FORD_LIGHTNING_ENABLED = os.environ.get("IOT_DISCOVERY_FORD_ENABLED", "1") != "0"
FORD_LIGHTNING_SAMPLE = os.environ.get("IOT_DISCOVERY_FORD_SAMPLE", "0") == "1"
LIVE_STATE_STALE_AFTER = max(90.0, LIVE_STATE_REFRESH_INTERVAL * 2.5)
BACKGROUND_TASK_SHUTDOWN_TIMEOUT_SECONDS = 4.0
BACKGROUND_TASK_SECOND_CANCEL_TIMEOUT_SECONDS = 1.0
STORE = SQLiteStore(DATA_DIR / "iot_discovery.db")
RETENTION_POLICY = RetentionPolicy.from_env()
registry = DeviceRegistry(store=STORE)
events = EventBroker()
live_state = LiveStateStore(STORE)
control_grants = ControlGrantStore()
operator_sessions = OperatorSessionManager()
operator_confirmations = OperatorControlConfirmationStore()
camera_stream_permits = CameraStreamPermitStore()
camera_stream_execution_lock = asyncio.Lock()
scan_lock = asyncio.Lock()
kasa_read_lock = asyncio.Lock()
upnp_read_lock = asyncio.Lock()
native_tv_read_lock = asyncio.Lock()


async def _on_live_state_change(snapshot: Any, changed_fields: list[str], source: str) -> None:
    await events.publish(
        "state.updated",
        {
            "device_id": snapshot.device_id,
            "source": source,
            "changed_fields": changed_fields,
            "state": snapshot.model_dump(mode="json"),
        },
    )


live_state.set_change_callback(_on_live_state_change)


class DiscoveryRequest(BaseModel):
    sources: list[str] | None = None
    timeout: float = Field(default=3.0, ge=0.5, le=15.0)


class CommandPlanRequest(BaseModel):
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class ControlReadinessRequest(CommandPlanRequest):
    expected_ip: str | None = None
    expected_mac: str | None = None


class OperatorPairRequest(BaseModel):
    token: str = Field(min_length=6, max_length=7)


class DeviceOverrideRequest(BaseModel):
    name: str | None = None
    category: str | None = None
    device_type: str | None = None
    area: str | None = Field(default=None, max_length=80)
    capabilities: set[str] = Field(default_factory=set)
    note: str | None = None


class QuickControlRequest(BaseModel):
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class OperatorAreaRequest(BaseModel):
    area: str | None = Field(default=None, max_length=80)


class ProposalTargetValidationRequest(BaseModel):
    parameters: dict[str, Any] = Field(default_factory=dict)


class InactiveControlProfileRegistrationRequest(BaseModel):
    proposal_id: str = Field(min_length=1, max_length=128)
    target_parameters: dict[str, Any] = Field(default_factory=dict)


class InactiveProfileActivationDecisionRequest(BaseModel):
    profile_id: str = Field(min_length=1, max_length=128)
    decision: Literal["approved", "rejected"]
    evidence_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    note: str | None = Field(default=None, max_length=500)

class InertPromotionRecordRequest(BaseModel):
    promotion_proposal_id: str = Field(min_length=1, max_length=128)


class DynamicExecutableProfileRegistrationRequest(BaseModel):
    registration_contract_id: str = Field(min_length=1, max_length=128)


class DynamicPhysicalControlTransitionRequest(BaseModel):
    action: Literal[
        "transition_authorized", "transition_authorization_revoked",
        "quarantine_released", "quarantine_restored",
    ]
    note: str | None = Field(default=None, max_length=500)



class CameraStreamPrepareRequest(BaseModel):
    profile_token: str = Field(min_length=1, max_length=256)
    acknowledge_stream_execution_intent: bool = False
    timeout: float = Field(default=3.0, ge=0.5, le=10.0)


class CameraStreamExecuteRequest(BaseModel):
    profile_token: str = Field(min_length=1, max_length=256)
    acknowledge_live_camera_playback: bool = False
    timeout: float = Field(default=3.0, ge=0.5, le=10.0)


class ControlReviewDecisionRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    adapter_id: str = Field(min_length=1, max_length=128)
    operation: str = Field(min_length=1, max_length=128)
    decision: Literal["approved", "rejected"]
    evidence_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    note: str | None = Field(default=None, max_length=500)


DISCOVERY_SOURCES = frozenset(discovery_source_names())


async def _run_source(name: str, timeout: float) -> list[Observation]:
    return await run_discovery_source(name, timeout)


async def _discover_internal(
    selected: list[str], timeout: float, trigger: str,
) -> dict[str, object]:
    unknown = sorted(set(selected) - DISCOVERY_SOURCES)
    if unknown:
        raise ValueError(f"Unknown sources: {', '.join(unknown)}")

    async with scan_lock:
        await events.publish("scan.started", {"sources": selected, "trigger": trigger})
        tasks = {
            name: asyncio.create_task(_run_source(name, timeout))
            for name in selected
        }
        counts: dict[str, int] = {}
        errors: dict[str, str] = {}
        all_observations: list[Observation] = []

        for name, task in tasks.items():
            try:
                source_observations = await task
                counts[name] = len(source_observations)
                all_observations.extend(source_observations)
                await events.publish(
                    "scan.source_completed",
                    {"source": name, "count": len(source_observations)},
                )
            except Exception as exc:
                counts[name] = 0
                errors[name] = f"{type(exc).__name__}: {exc}"
                await events.publish(
                    "scan.source_failed",
                    {"source": name, "error": errors[name]},
                )

        ephemeral_ble = sum(1 for item in all_observations if item.source.value == "ble" and item.metadata.get("ephemeral"))
        durable_observations = [item for item in all_observations if not item.metadata.get("ephemeral")]
        before = await registry.stats()
        ingested = await registry.ingest_many(durable_observations)
        current_devices = await registry.list_devices()
        after = await registry.stats()
        result: dict[str, object] = {
            "observations": sum(counts.values()),
            "persisted_observations": len(ingested),
            "ambiguous_observations": after.get("ambiguous_observations", 0) - before.get("ambiguous_observations", 0),
            "ephemeral_ble": ephemeral_ble,
            "by_source": counts,
            "errors": errors,
            "device_count": len(current_devices),
            "new_devices": max(0, after.get("devices", 0) - before.get("devices", 0)),
            "stats": after,
            "devices": current_devices,
        }
        await events.publish(
            "scan.completed",
            {
                "trigger": trigger,
                "observations": result["observations"],
                "persisted_observations": result["persisted_observations"],
                "ambiguous_observations": result["ambiguous_observations"],
                "ephemeral_ble": result["ephemeral_ble"],
                "device_count": result["device_count"],
                "new_devices": result["new_devices"],
                "by_source": counts,
                "errors": errors,
                "stats": after,
            },
        )
        return result


class RestartableMCPApp:
    def __init__(self) -> None:
        self.app: Any | None = None

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if self.app is not None:
            await self.app(scope, receive, send)
            return
        if scope.get("type") == "http":
            body = b'{"error":"MCP service is starting"}'
            headers = [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ]
            await send({"type": "http.response.start", "status": 503, "headers": headers})
            await send({"type": "http.response.body", "body": body})
        elif scope.get("type") == "websocket":
            await send({"type": "websocket.close", "code": 1013})


mcp_proxy = RestartableMCPApp()
vehicle_mcp_proxy = VehicleMCPGateway(lambda: FORD_LIGHTNING_ENABLED)


async def _reconcile_kasa_metadata_internal(trigger: str) -> dict[str, Any]:
    async with kasa_read_lock:
        await events.publish("kasa.metadata_reconcile_started", {"trigger": trigger})
        result = await reconcile_kasa_metadata(
            registry,
            timeout=3.0,
            state_store=live_state,
            state_stale_after_seconds=LIVE_STATE_STALE_AFTER,
        )
        await events.publish(
            "kasa.metadata_reconcile_completed",
            {
                "trigger": trigger,
                "configured": result["configured"],
                "eligible": result["eligible"],
                "attempted": result["attempted"],
                "updated": result["updated"],
                "aliases": result["aliases"],
                "errors": result["errors"],
            },
        )
        await events.publish(
            "state.refresh_completed",
            {
                "provider": "kasa", "trigger": f"{trigger}:metadata",
                "configured": result["configured"], "updated": result["updated"],
                "errors": result["errors"],
            },
        )
        return result


async def _publish_live_state(
    device_id: str, source: str, values: dict[str, Any], stale_after_seconds: float,
    *, replace_source: bool = True,
) -> dict[str, Any]:
    snapshot = await live_state.update(
        device_id, source, values, stale_after_seconds=stale_after_seconds,
        replace_source=replace_source,
    )
    return snapshot.model_dump(mode="json")


async def _publish_provider_read(device_id: str, provider_read: Any) -> dict[str, Any]:
    if not provider_read.normalized_values:
        return (await live_state.get(device_id)).model_dump(mode="json")
    if provider_read.replace_source:
        return await _publish_live_state(
            device_id, provider_read.provider_id, provider_read.normalized_values,
            LIVE_STATE_STALE_AFTER,
        )
    return await _publish_live_state(
        device_id, provider_read.provider_id, provider_read.normalized_values,
        LIVE_STATE_STALE_AFTER, replace_source=False,
    )


def _safe_kasa_state_error(exc: Exception) -> dict[str, str]:
    if isinstance(exc, KasaReadFailure):
        payload = {'category': exc.category, 'reason': exc.reason}
        if exc.stage:
            payload['stage'] = exc.stage
        return payload
    if isinstance(exc, KasaCredentialsNotConfigured):
        return {"category": "credentials", "reason": "credentials_not_configured"}
    return {"category": "internal", "reason": type(exc).__name__}


async def _refresh_kasa_live_state_internal(trigger: str) -> dict[str, Any]:
    status = current_kasa_credential_status()
    devices = [item for item in await registry.list_devices() if "kasa.local" in item.capabilities]
    result: dict[str, Any] = {
        "configured": status.configured, "eligible": len(devices),
        "attempted": 0, "updated": 0, "errors": {},
    }
    if not status.configured:
        return result
    async with kasa_read_lock:
        await events.publish("state.refresh_started", {"provider": "kasa", "trigger": trigger})
        for item in devices:
            result["attempted"] += 1
            try:
                provider_read = await read_state_provider(
                    item, "kasa-local", timeout=3.0
                )
                await _publish_provider_read(item.id, provider_read)
            except Exception as exc:
                result["errors"][item.id] = _safe_kasa_state_error(exc)
                continue
            result["updated"] += 1
    await events.publish(
        "state.refresh_completed",
        {"provider": "kasa", "trigger": trigger, **result},
    )
    return result


def _safe_upnp_action_failures(state: Any) -> list[dict[str, str]]:
    failures: list[dict[str, str]] = []
    for action in getattr(state, "actions", []):
        if not getattr(action, "error", None):
            continue
        failures.append({
            "service_type": str(getattr(action, "service_type", "")),
            "action": str(getattr(action, "action", "")),
            "error_type": str(action.error).split(":", 1)[0],
        })
    return failures


async def _refresh_upnp_live_state_internal(trigger: str) -> dict[str, Any]:
    devices = [
        item for item in await registry.list_devices()
        if "media.upnp_renderer" in item.capabilities
    ]
    result: dict[str, Any] = {
        "eligible": len(devices), "attempted": 0, "updated": 0,
        "partial": 0, "unavailable": 0, "errors": {},
    }
    async with upnp_read_lock:
        await events.publish(
            "state.refresh_started", {"provider": "upnp-av", "trigger": trigger}
        )
        for item in devices:
            result["attempted"] += 1
            try:
                provider_read = await read_state_provider(item, "upnp-av", timeout=3.0)
            except Exception as exc:
                result["errors"][item.id] = {
                    "category": "read_failure", "reason": type(exc).__name__,
                }
                continue
            state = provider_read.state
            if not getattr(state, "verified", False):
                result["unavailable"] += 1
                result["errors"][item.id] = {
                    "category": "adapter_unavailable", "reason": "probe_unverified",
                }
                continue
            action_failures = _safe_upnp_action_failures(state)
            if provider_read.normalized_values:
                await _publish_provider_read(item.id, provider_read)
                result["updated"] += 1
                if action_failures:
                    result["partial"] += 1
                    result["errors"][item.id] = {
                        "category": "partial_read",
                        "reason": ",".join(
                            sorted({entry["error_type"] for entry in action_failures})
                        ),
                        "actions": action_failures,
                    }
            else:
                result["unavailable"] += 1
                if action_failures:
                    result["errors"][item.id] = {
                        "category": "read_actions_failed",
                        "reason": ",".join(
                            sorted({entry["error_type"] for entry in action_failures})
                        ),
                        "actions": action_failures,
                    }
                else:
                    result["errors"][item.id] = {
                        "category": "no_normalized_state",
                        "reason": "no_readable_values",
                    }
    await events.publish(
        "state.refresh_completed",
        {"provider": "upnp-av", "trigger": trigger, **result},
    )
    return result


async def _refresh_samsung_live_state_internal(trigger: str) -> dict[str, Any]:
    devices = [
        item for item in await registry.list_devices()
        if supports_state_provider(item, "samsung-tv-websocket")
    ]
    result: dict[str, Any] = {
        "eligible": len(devices), "attempted": 0, "updated": 0,
        "unavailable": 0, "errors": {},
    }
    async with native_tv_read_lock:
        await events.publish(
            "state.refresh_started",
            {"provider": "samsung-tv-websocket", "trigger": trigger},
        )
        for item in devices:
            result["attempted"] += 1
            try:
                provider_read = await read_state_provider(
                    item, "samsung-tv-websocket", timeout=3.0
                )
            except Exception as exc:
                result["errors"][item.id] = {
                    "category": "read_failure", "reason": type(exc).__name__,
                }
                continue
            state = provider_read.state
            if not getattr(state, "verified", False):
                result["unavailable"] += 1
                result["errors"][item.id] = {
                    "category": "adapter_unavailable",
                    "reason": str(getattr(state, "error", None) or "unverified_response"),
                }
                continue
            if provider_read.normalized_values:
                await _publish_provider_read(item.id, provider_read)
                result["updated"] += 1
            else:
                result["unavailable"] += 1
                result["errors"][item.id] = {
                    "category": "no_normalized_state", "reason": "no_readable_values",
                }
    await events.publish(
        "state.refresh_completed",
        {"provider": "samsung-tv-websocket", "trigger": trigger, **result},
    )
    return result


async def _refresh_lg_live_state_internal(trigger: str) -> dict[str, Any]:
    devices = [
        item for item in await registry.list_devices()
        if supports_state_provider(item, "lg-webos-ssap")
    ]
    configured = [
        item for item in devices
        if current_lg_webos_credential_status(item).configured
    ]
    result: dict[str, Any] = {
        "configured": bool(configured), "eligible": len(devices),
        "configured_devices": len(configured),
        "attempted": 0, "updated": 0, "unavailable": 0, "errors": {},
    }
    if not configured:
        return result
    async with native_tv_read_lock:
        await events.publish(
            "state.refresh_started",
            {"provider": "lg-webos-ssap", "trigger": trigger},
        )
        for item in devices:
            if not current_lg_webos_credential_status(item).configured:
                result["unavailable"] += 1
                result["errors"][item.id] = {
                    "category": "credentials",
                    "reason": "device_credentials_not_configured",
                }
                continue
            result["attempted"] += 1
            try:
                provider_read = await read_state_provider(
                    item, "lg-webos-ssap", timeout=3.0
                )
            except Exception as exc:
                result["errors"][item.id] = {
                    "category": "read_failure", "reason": type(exc).__name__,
                }
                continue
            state = provider_read.state
            if not getattr(state, "verified", False) or not getattr(state, "registered", False):
                result["unavailable"] += 1
                result["errors"][item.id] = {
                    "category": "adapter_unavailable",
                    "reason": str(getattr(state, "error", None) or "unverified_response"),
                }
                continue
            if provider_read.normalized_values:
                await _publish_provider_read(item.id, provider_read)
                result["updated"] += 1
            else:
                result["unavailable"] += 1
                result["errors"][item.id] = {
                    "category": "no_normalized_state", "reason": "no_readable_values",
                }
    await events.publish(
        "state.refresh_completed",
        {"provider": "lg-webos-ssap", "trigger": trigger, **result},
    )
    return result


async def _auto_discovery_loop() -> None:
    await asyncio.sleep(5)
    while True:
        try:
            await _discover_internal(sorted(DISCOVERY_SOURCES), 3.0, "automatic")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await events.publish("scan.loop_error", {"error": f"{type(exc).__name__}: {exc}"})
        await asyncio.sleep(SCAN_INTERVAL)


async def _kasa_metadata_loop() -> None:
    await asyncio.sleep(15)
    while True:
        try:
            await _reconcile_kasa_metadata_internal("automatic")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await events.publish(
                "kasa.metadata_reconcile_loop_error",
                {"error_type": type(exc).__name__},
            )
        await asyncio.sleep(KASA_METADATA_REFRESH_INTERVAL)


async def _kasa_live_state_loop() -> None:
    await asyncio.sleep(LIVE_STATE_REFRESH_INTERVAL)
    while True:
        try:
            await _refresh_kasa_live_state_internal("automatic")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await events.publish(
                "state.refresh_loop_error",
                {"provider": "kasa", "error_type": type(exc).__name__},
            )
        await asyncio.sleep(LIVE_STATE_REFRESH_INTERVAL)


async def _upnp_live_state_loop() -> None:
    await asyncio.sleep(min(30.0, LIVE_STATE_REFRESH_INTERVAL))
    while True:
        try:
            await _refresh_upnp_live_state_internal("automatic")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await events.publish(
                "state.refresh_loop_error",
                {"provider": "upnp-av", "error_type": type(exc).__name__},
            )
        await asyncio.sleep(LIVE_STATE_REFRESH_INTERVAL)


async def _samsung_live_state_loop() -> None:
    await asyncio.sleep(min(45.0, LIVE_STATE_REFRESH_INTERVAL))
    while True:
        try:
            await _refresh_samsung_live_state_internal("automatic")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await events.publish(
                "state.refresh_loop_error",
                {"provider": "samsung-tv-websocket", "error_type": type(exc).__name__},
            )
        await asyncio.sleep(LIVE_STATE_REFRESH_INTERVAL)


async def _lg_live_state_loop() -> None:
    await asyncio.sleep(min(60.0, LIVE_STATE_REFRESH_INTERVAL))
    while True:
        try:
            await _refresh_lg_live_state_internal("automatic")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await events.publish(
                "state.refresh_loop_error",
                {"provider": "lg-webos-ssap", "error_type": type(exc).__name__},
            )
        await asyncio.sleep(LIVE_STATE_REFRESH_INTERVAL)


async def _cancel_background_tasks(
    tasks: list[asyncio.Task[None]],
    publish: Any,
) -> list[str]:
    if not tasks:
        return []
    for task in tasks:
        task.cancel()
    done, pending = await asyncio.wait(
        tasks, timeout=BACKGROUND_TASK_SHUTDOWN_TIMEOUT_SECONDS
    )
    if pending:
        names = sorted(task.get_name() for task in pending)
        await publish(
            "service.background_shutdown_delayed",
            {"tasks": names, "second_cancel": True},
        )
        for task in pending:
            task.cancel()
        done_again, pending = await asyncio.wait(
            pending, timeout=BACKGROUND_TASK_SECOND_CANCEL_TIMEOUT_SECONDS
        )
        done.update(done_again)
    for task in done:
        if task.cancelled():
            continue
        try:
            task.result()
        except Exception as exc:
            await publish(
                "service.background_task_exit_error",
                {"task": task.get_name(), "error_type": type(exc).__name__},
            )
    remaining = sorted(task.get_name() for task in pending)
    if remaining:
        await publish(
            "service.background_shutdown_incomplete",
            {"tasks": remaining},
        )
    return remaining

lightning = LightningService(DATA_DIR)
if FORD_LIGHTNING_SAMPLE:
    lightning.use_sample(normalize_telemetry(sample_telemetry()), dict(SAMPLE_INFO))


@asynccontextmanager
async def lifespan(_: FastAPI):
    operator_sessions.restore_persistent()
    camera_stream_permits.clear()
    clear_linked_safe_control_profiles()
    try:
        await _rehydrate_dynamic_execution_lookup()
    except Exception as exc:
        clear_linked_safe_control_profiles()
        await events.publish(
            "control.dynamic_execution_lookup_rehydrate_failed",
            {"error_type": type(exc).__name__},
        )
    mcp_server = create_mcp_server(
        registry,
        _discover_internal,
        live_state,
        lambda latest_only, limit: STORE.control_review_decisions(
            latest_only=latest_only, limit=limit
        ),
        lambda limit: STORE.inactive_control_profiles(limit=limit),
        lambda latest_only, limit: STORE.inactive_profile_activation_decisions(
            latest_only=latest_only, limit=limit
        ),
        lambda limit: STORE.inert_promotion_records(limit=limit),
        lambda limit: STORE.dynamic_executable_profiles(limit=limit),
        lambda latest_only, limit: STORE.dynamic_execution_link_events(
            latest_only=latest_only, limit=limit
        ),
        lambda latest_only, limit: STORE.dynamic_physical_transition_events(
            latest_only=latest_only, limit=limit
        ),
    )
    mcp_http_app = mcp_server.streamable_http_app(
        streamable_http_path="/",
        json_response=True,
        stateless_http=True,
        host="0.0.0.0",
    )
    vehicle_server = create_vehicle_mcp_server(lambda: lightning.snapshot())
    vehicle_http_app = vehicle_server.streamable_http_app(
        streamable_http_path="/", json_response=True, stateless_http=True, host="0.0.0.0",
    )
    mcp_proxy.app = mcp_http_app
    vehicle_mcp_proxy.app = vehicle_http_app
    try:
        async with (mcp_http_app.router.lifespan_context(mcp_http_app),
                    vehicle_http_app.router.lifespan_context(vehicle_http_app)):
            await events.publish(
                "service.started",
                {
                    "version": __version__,
                    "auto_discovery": AUTO_DISCOVERY,
                    "scan_interval": SCAN_INTERVAL,
                    "kasa_metadata_reconcile": KASA_METADATA_RECONCILE,
                    "kasa_metadata_refresh_interval": KASA_METADATA_REFRESH_INTERVAL,
                    "live_state_auto_refresh": LIVE_STATE_AUTO_REFRESH,
                    "live_state_refresh_interval": LIVE_STATE_REFRESH_INTERVAL,
                    "live_state_stale_after": LIVE_STATE_STALE_AFTER,
                },
            )
            tasks: list[asyncio.Task[None]] = []
            tasks.append(asyncio.create_task(
                _dynamic_execution_link_reconciliation_loop(),
                name="dynamic-execution-link-reconciliation",
            ))
            if RETENTION_POLICY.enabled:
                tasks.append(asyncio.create_task(
                    retention_loop(STORE, RETENTION_POLICY, events.publish),
                    name="observation-retention",
                ))
            if AUTO_DISCOVERY:
                tasks.append(asyncio.create_task(
                    _auto_discovery_loop(), name="auto-discovery"
                ))
            if KASA_METADATA_RECONCILE:
                tasks.append(asyncio.create_task(
                    _kasa_metadata_loop(), name="kasa-metadata-reconcile"
                ))
            if FORD_LIGHTNING_ENABLED and not FORD_LIGHTNING_SAMPLE:
                tasks.append(asyncio.create_task(lightning.run(), name="ford-lightning"))
            if LIVE_STATE_AUTO_REFRESH:
                tasks.append(asyncio.create_task(
                    _kasa_live_state_loop(), name="kasa-live-state"
                ))
                tasks.append(asyncio.create_task(
                    _upnp_live_state_loop(), name="upnp-live-state"
                ))
                tasks.append(asyncio.create_task(
                    _samsung_live_state_loop(), name="samsung-live-state"
                ))
                tasks.append(asyncio.create_task(
                    _lg_live_state_loop(), name="lg-live-state"
                ))
            try:
                yield
            finally:
                remaining = await _cancel_background_tasks(tasks, events.publish)
                await events.publish(
                    "service.stopped",
                    {"version": __version__, "background_tasks_remaining": remaining},
                )
    finally:
        operator_sessions.clear_memory()
        camera_stream_permits.clear()
        clear_linked_safe_control_profiles()
        mcp_proxy.app = None
        vehicle_mcp_proxy.app = None


app = FastAPI(
    title="Project iOt Discovery",
    version=__version__,
    description="Local-first universal device discovery and control plane",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/mcp", mcp_proxy, name="mcp")
app.mount("/vehicle-mcp", vehicle_mcp_proxy, name="vehicle-mcp")


@app.get("/", include_in_schema=False)
async def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/touch", include_in_schema=False)
async def touch_dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "touch.html")


async def _close_local_touch_kiosk() -> None:
    """Close only a Chromium process launched in Project iOt kiosk mode."""
    await asyncio.sleep(0.35)
    proc_root = Path("/proc")
    own_uid = os.getuid()
    for proc_dir in proc_root.iterdir():
        if not proc_dir.name.isdigit():
            continue
        try:
            if proc_dir.stat().st_uid != own_uid:
                continue
            cmdline = (proc_dir / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "ignore")
            if "chromium" not in cmdline or not ("--kiosk" in cmdline or "--app=https://127.0.0.1:8080/touch" in cmdline):
                continue
            if "127.0.0.1:8080/touch" not in cmdline and "localhost:8080/touch" not in cmdline:
                continue
            os.kill(int(proc_dir.name), 15)
        except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
            continue


@app.post("/touch/exit", include_in_schema=False)
async def exit_touch_dashboard(request: Request) -> dict[str, str]:
    client_host = request.client.host if request.client else ""
    if client_host not in {"127.0.0.1", "::1"}:
        raise HTTPException(status_code=403, detail="Touchscreen exit is local-only")
    asyncio.create_task(_close_local_touch_kiosk())
    return {"status": "closing"}


@app.post("/touch/keyboard/{action}", include_in_schema=False)
async def touch_keyboard(request: Request, action: str) -> dict[str, object]:
    client_host = request.client.host if request.client else ""
    if client_host not in {"127.0.0.1", "::1"}:
        raise HTTPException(status_code=403, detail="Touchscreen keyboard is local-only")
    if action not in {"show", "hide", "toggle"}:
        raise HTTPException(status_code=400, detail="Keyboard action must be show, hide, or toggle")

    env = os.environ.copy()
    env["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={env['XDG_RUNTIME_DIR']}/bus"

    if action == "toggle":
        query = await asyncio.create_subprocess_exec(
            "busctl", "--user", "get-property",
            "sm.puri.OSK0", "/sm/puri/OSK0", "sm.puri.OSK0", "Visible",
            env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await query.communicate()
        visible = query.returncode == 0 and stdout.decode("utf-8", "ignore").strip().endswith("true")
        visible = not visible
    else:
        visible = action == "show"

    proc = await asyncio.create_subprocess_exec(
        "busctl", "--user", "call",
        "sm.puri.OSK0", "/sm/puri/OSK0", "sm.puri.OSK0", "SetVisible", "b",
        "true" if visible else "false",
        env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise HTTPException(status_code=503, detail=stderr.decode("utf-8", "ignore").strip() or "Squeekboard unavailable")
    return {"status": "ok", "visible": visible}

@app.get("/api/vehicles/lightning")
async def lightning_status(request: Request, response: Response) -> dict[str, object]:
    """Sensitive read-only status; require a paired operator over HTTPS or loopback."""
    headers = {"Cache-Control": "no-store, private"}
    response.headers.update(headers)
    if not FORD_LIGHTNING_ENABLED and not FORD_LIGHTNING_SAMPLE:
        raise HTTPException(status_code=503, detail="Lightning integration is disabled.", headers=headers)
    # Only the explicit, synthetic screenshot/demo mode may serve sample data publicly.
    if not (FORD_LIGHTNING_SAMPLE and lightning.state.sample):
        status = operator_sessions.verify(
            request.cookies.get(OPERATOR_COOKIE_NAME), scheme=request.url.scheme,
            client_host=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
        if not status.authenticated:
            raise HTTPException(status_code=403, detail="Pair an operator to view vehicle status.", headers=headers)
    return lightning.snapshot()


@app.get("/api/info")
async def api_info() -> dict[str, object]:
    return {"name": "Project iOt Discovery", "version": __version__, "docs": "/docs", "mcp": "/mcp/"}


@app.get("/health")
async def health() -> dict[str, object]:
    live_state_stats = await live_state.stats()
    return {
        "status": "ok",
        "version": __version__,
        "hailo_device_present": Path("/dev/hailo0").exists(),
        "persistence": "sqlite",
        "discovery_sources": sorted(DISCOVERY_SOURCES),
        "auto_discovery": AUTO_DISCOVERY,
        "scan_interval_seconds": SCAN_INTERVAL,
        "kasa_metadata_reconcile": KASA_METADATA_RECONCILE,
        "kasa_metadata_refresh_interval_seconds": KASA_METADATA_REFRESH_INTERVAL,
        "live_state_auto_refresh": LIVE_STATE_AUTO_REFRESH,
        "live_state_refresh_interval_seconds": LIVE_STATE_REFRESH_INTERVAL,
        "live_state_stale_after_seconds": LIVE_STATE_STALE_AFTER,
        "live_state": live_state_stats,
        "live_events": "/ws/events",
        "mcp": "/mcp/",
        "control_enabled": current_control_policy().enabled,
    }


@app.get("/devices", response_model=list[DeviceRecord])
async def devices() -> list[DeviceRecord]:
    return await registry.list_devices()


@app.get("/vendor-cloud/providers")
async def vendor_cloud_providers() -> dict[str, object]:
    from .vendor_cloud_providers import (
        vendor_cloud_provider_catalog,
    )

    providers = vendor_cloud_provider_catalog()

    return {
        "providers": [
            provider.model_dump(mode="json")
            for provider in providers
        ],
        "provider_count": len(providers),
        "read_only": True,
        "authentication_performed": False,
        "live_view_performed": False,
        "execution_surface_exposed": False,
        "control_supported": False,
    }


@app.get("/vendor-cloud/inventory")
async def vendor_cloud_inventory() -> dict[str, object]:
    from .vendor_cloud_providers import (
        build_vendor_cloud_inventory,
    )

    devices = await registry.list_devices()

    return build_vendor_cloud_inventory(
        devices
    ).model_dump(mode="json")


@app.get("/cameras")
async def cameras() -> dict[str, object]:
    devices = await registry.list_devices()
    return build_camera_inventory(devices).model_dump(mode="json")


@app.get("/cameras/access-capabilities")
async def camera_access_capabilities() -> dict[str, object]:
    devices = await registry.list_devices()
    return build_camera_access_inventory(devices).model_dump(mode="json")


@app.post("/cameras/{device_id}/verify-access")
async def verify_camera_access_route(
    device_id: str,
    timeout: float = Query(default=1.5, ge=0.2, le=5.0),
) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id != device_id:
            continue
        try:
            result = await run_camera_access_verification(item, timeout=timeout)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result.model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.post("/cameras/{device_id}/verify-protocols")
async def verify_camera_protocols_route(
    device_id: str,
    timeout: float = Query(default=1.5, ge=0.2, le=5.0),
) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id != device_id:
            continue
        try:
            result = await run_camera_protocol_verification(item, timeout=timeout)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result.model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.get("/cameras/{device_id}/credential-status")
async def camera_credential_status(device_id: str) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id == device_id:
            return current_camera_credential_status(item).model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.post("/cameras/{device_id}/media-metadata")
async def camera_media_metadata(
    device_id: str,
    timeout: float = Query(default=3.0, ge=0.5, le=10.0),
) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id == device_id:
            result = await discover_onvif_media_metadata(
                item,
                timeout=timeout,
            )
            return result.model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.post("/cameras/{device_id}/sdp-metadata")
async def camera_sdp_metadata(
    device_id: str,
    timeout: float = Query(default=3.0, ge=0.5, le=10.0),
) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id == device_id:
            result = await discover_rtsp_sdp_metadata(
                item,
                timeout=timeout,
            )
            return result.model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.get("/cameras/stream-backend")
async def camera_stream_backend() -> dict[str, object]:
    return current_gstreamer_backend_status().model_dump(mode="json")


@app.get("/cameras/stream-engine")
async def camera_stream_engine() -> dict[str, object]:
    return current_stream_engine_status().model_dump(mode="json")


@app.get("/cameras/stream-execution-policy")
async def camera_stream_execution_policy() -> dict[str, object]:
    policy = current_stream_execution_policy()
    return {
        **policy.model_dump(mode="json"),
        "active_permits": camera_stream_permits.active_count(),
        "permit_tokens_exposed_in_status": False,
        "execution_surface_exposed": True,
        "playback_enabled": policy.playback_enabled,
        "bounded_execution_seconds": policy.bounded_execution_seconds,
        "target_media_buffers": policy.target_media_buffers,
        "latency_ms": policy.latency_ms,
        "playback_performed": False,
        "stream_fetch_performed": False,
    }


@app.post("/operator/cameras/{device_id}/stream-execution/prepare")
async def operator_prepare_camera_stream_execution(
    device_id: str,
    request_body: CameraStreamPrepareRequest,
    request: Request,
    response: Response,
    csrf_token: str | None = Header(
        default=None,
        alias=OPERATOR_CSRF_HEADER,
    ),
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"

    if not request_body.acknowledge_stream_execution_intent:
        raise HTTPException(
            status_code=400,
            detail=(
                "Explicit acknowledgment of camera stream execution intent "
                "is required."
            ),
        )

    operator_cookie = _require_operator_session(
        request,
        csrf_token,
    )

    try:
        require_stream_execution_policy(
            device_id,
            request_body.profile_token,
        )
    except PermissionError as exc:
        raise HTTPException(
            status_code=403,
            detail=str(exc),
        ) from exc

    engine = current_stream_engine_status()
    if not engine.backend_ready:
        raise HTTPException(
            status_code=503,
            detail="Camera stream engine backend is not ready.",
        )

    target = next(
        (
            item
            for item in await registry.list_devices()
            if item.id == device_id
        ),
        None,
    )
    if target is None:
        raise HTTPException(
            status_code=404,
            detail="Device not found",
        )

    metadata = await discover_rtsp_sdp_metadata(
        target,
        timeout=request_body.timeout,
    )
    if metadata.status != "available":
        raise HTTPException(
            status_code=409,
            detail=(
                "Current RTSP metadata is not available for stream "
                f"preparation: {metadata.status}"
            ),
        )

    profile = next(
        (
            item
            for item in metadata.profiles
            if item.profile_token == request_body.profile_token
            and item.status == "available"
        ),
        None,
    )
    if profile is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Requested RTSP profile is not currently available."
            ),
        )

    try:
        intent = build_stream_execution_intent(
            target,
            profile,
        )
        issued = camera_stream_permits.issue(
            intent,
            operator_cookie=operator_cookie,
        )
    except (PermissionError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail=str(exc),
        ) from exc

    return {
        **issued.model_dump(mode="json"),
        "prepared": True,
        "permit_header": CAMERA_STREAM_PERMIT_HEADER,
        "operator_session_bound": True,
        "csrf_required": True,
        "execution_surface_exposed": True,
        "playback_enabled": current_stream_execution_policy().playback_enabled,
        "playback_performed": False,
        "stream_fetch_performed": False,
        "device_mutation_performed": False,
    }


@app.post("/operator/cameras/{device_id}/stream-execution/execute")
async def operator_execute_camera_stream(
    device_id: str,
    request_body: CameraStreamExecuteRequest,
    request: Request,
    response: Response,
    csrf_token: str | None = Header(
        default=None,
        alias=OPERATOR_CSRF_HEADER,
    ),
    permit: str | None = Header(
        default=None,
        alias=CAMERA_STREAM_PERMIT_HEADER,
    ),
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"

    if not request_body.acknowledge_live_camera_playback:
        raise HTTPException(
            status_code=400,
            detail=(
                "Explicit acknowledgment of live camera playback is required."
            ),
        )

    operator_cookie = _require_operator_session(
        request,
        csrf_token,
    )

    try:
        policy = require_stream_playback_policy(
            device_id,
            request_body.profile_token,
        )
    except PermissionError as exc:
        raise HTTPException(
            status_code=403,
            detail=str(exc),
        ) from exc

    if not permit:
        raise HTTPException(
            status_code=403,
            detail="A prepared single-use camera stream permit is required.",
        )

    if camera_stream_execution_lock.locked():
        raise HTTPException(
            status_code=409,
            detail="Another bounded camera stream execution is active.",
        )

    engine = current_stream_engine_status()
    if not engine.backend_ready:
        raise HTTPException(
            status_code=503,
            detail="Camera stream engine backend is not ready.",
        )

    async with camera_stream_execution_lock:
        target = next(
            (
                item
                for item in await registry.list_devices()
                if item.id == device_id
            ),
            None,
        )
        if target is None:
            raise HTTPException(
                status_code=404,
                detail="Device not found",
            )

        metadata = await discover_rtsp_sdp_metadata(
            target,
            timeout=request_body.timeout,
        )
        if metadata.status != "available":
            raise HTTPException(
                status_code=409,
                detail=(
                    "Current RTSP metadata is not available for bounded "
                    f"execution: {metadata.status}"
                ),
            )

        profile = next(
            (
                item
                for item in metadata.profiles
                if item.profile_token == request_body.profile_token
                and item.status == "available"
            ),
            None,
        )
        if profile is None:
            raise HTTPException(
                status_code=409,
                detail="Requested RTSP profile is not currently available.",
            )

        try:
            intent = build_stream_execution_intent(
                target,
                profile,
            )
            credentials = camera_credentials(target)
            spec = build_camera_stream_session_spec(
                target,
                profile,
                intent,
                latency_ms=policy.latency_ms,
            )
        except CameraCredentialsNotConfigured as exc:
            raise HTTPException(
                status_code=503,
                detail="Camera credentials are not configured.",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=409,
                detail=str(exc),
            ) from exc

        operator_cookie = _require_operator_session(
            request,
            csrf_token,
        )
        try:
            policy = require_stream_playback_policy(
                device_id,
                request_body.profile_token,
            )
        except PermissionError as exc:
            raise HTTPException(
                status_code=403,
                detail=str(exc),
            ) from exc

        try:
            consumed = camera_stream_permits.consume(
                permit,
                intent,
                operator_cookie=operator_cookie,
            )
        except PermissionError as exc:
            raise HTTPException(
                status_code=403,
                detail=str(exc),
            ) from exc

        try:
            result = await asyncio.to_thread(
                execute_bounded_camera_stream,
                spec,
                device_id=device_id,
                credentials=credentials,
                target_media_buffers=policy.target_media_buffers,
                max_seconds=float(policy.bounded_execution_seconds),
            )
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail="Bounded camera stream execution failed.",
            ) from exc
        finally:
            credentials = None

    return {
        **result.model_dump(mode="json"),
        "authorization_consumed": consumed.single_use_consumed,
        "operator_session_bound": True,
        "csrf_required": True,
        "permit_single_use": True,
        "raw_media_exposed": False,
        "credentials_exposed": False,
        "device_mutation_performed": False,
    }


@app.post("/cameras/{device_id}/stream-readiness")
async def camera_stream_readiness_route(
    device_id: str,
    timeout: float = Query(default=3.0, ge=0.5, le=10.0),
) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id == device_id:
            result = await camera_stream_readiness(
                item,
                timeout=timeout,
            )
            return result.model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.get("/devices/{device_id}", response_model=DeviceRecord)
async def device(device_id: str) -> DeviceRecord:
    for item in await registry.list_devices():
        if item.id == device_id:
            return item
    raise HTTPException(status_code=404, detail="Device not found")


@app.get("/live-state")
async def list_live_state(fresh_only: bool = Query(default=False)) -> list[dict[str, object]]:
    snapshots = await live_state.list(fresh_only=fresh_only)
    return [item.model_dump(mode="json") for item in snapshots]


@app.get("/live-state/stats")
async def live_state_stats() -> dict[str, int]:
    return await live_state.stats()


@app.get("/devices/{device_id}/live-state")
async def device_live_state(device_id: str) -> dict[str, object]:
    known = {item.id for item in await registry.list_devices()}
    if device_id not in known:
        raise HTTPException(status_code=404, detail="Device not found")
    return (await live_state.get(device_id)).model_dump(mode="json")


@app.put("/devices/{device_id}/override")
async def set_device_override(
    device_id: str,
    request: DeviceOverrideRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, object]:
    decision = authorize("admin", authorization)
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    try:
        existing_area = None
        if "area" not in request.model_fields_set:
            existing = next((item for item in await registry.list_devices() if item.id == device_id), None)
            existing_area = existing.area if existing is not None else None
        updated = await registry.set_override(
            device_id,
            name=request.name,
            category=request.category,
            device_type=request.device_type,
            area=request.area if "area" in request.model_fields_set else existing_area,
            capabilities=set(request.capabilities),
            note=request.note,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Device not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return updated.model_dump(mode="json") | {"display_name": updated.display_name}


@app.get("/stats")
async def stats() -> dict[str, int]:
    return await registry.stats()


@app.get("/adapters")
async def adapters() -> list[dict[str, object]]:
    return adapter_runtime_catalog()


@app.get("/discovery-sources")
async def discovery_sources() -> list[dict[str, object]]:
    return discovery_source_catalog()


@app.get("/command-planners")
async def command_planners() -> list[dict[str, object]]:
    return command_planner_catalog()


@app.get("/registry-integrity")
async def registry_integrity() -> dict[str, object]:
    return registry_integrity_report()


@app.get("/device-identity-integrity")
async def device_identity_integrity() -> dict[str, object]:
    return device_identity_integrity_report(await registry.list_devices())


@app.get("/control-policy")
async def control_policy() -> dict[str, object]:
    return current_control_policy().model_dump(mode="json")


@app.get("/control-executors")
async def control_executors() -> list[dict[str, object]]:
    return control_executor_catalog()


@app.get("/security-policy")
async def security_policy() -> dict[str, object]:
    admin = authorize("admin", None)
    control = authorize("control", None)
    operator_policy = current_operator_session_policy()
    operator_broker = current_operator_control_policy()
    control_lease = current_operator_control_lease()
    stream_policy = current_stream_execution_policy()
    return {
        "admin_token_configured": admin.configured,
        "control_token_configured": control.configured,
        "admin_mutations_require_bearer": True,
        "control_grant_issuance_requires_bearer": True,
        "control_execution_requires_single_use_grant": True,
        "control_grant_ttl_seconds": control_grant_ttl_seconds(),
        "control_requires_explicit_device_scope": True,
        "control_requires_explicit_adapter_scope": True,
        "control_requires_explicit_operation_scope": True,
        "mcp_mutating_control_exposed": False,
        "unified_inventory_enabled": unified_inventory_enabled(),
        "operator_sessions_enabled": operator_policy.enabled,
        "operator_session_ttl_seconds": operator_policy.ttl_seconds,
        "operator_pairing_ttl_seconds": operator_policy.pairing_ttl_seconds,
        "operator_pairing_requires_secure_transport": operator_policy.secure_transport_required,
        "operator_local_panel_persistence_enabled": operator_policy.local_panel_persistence_enabled,
        "operator_local_panel_ttl_seconds": operator_policy.local_panel_ttl_seconds,
        "dashboard_mutating_control_exposed": operator_broker.enabled and control_lease.active,
        "dashboard_operator_control_ui_present": True,
        "operator_control_broker_present": True,
        "operator_control_broker_enabled": operator_broker.enabled,
        "operator_control_lease_configured": control_lease.configured,
        "operator_control_lease_active": control_lease.active,
        "operator_control_lease_expires_at": control_lease.expires_at,
        "operator_control_lease_remaining_seconds": control_lease.remaining_seconds,
        "operator_control_requires_session_csrf": True,
        "operator_control_requires_explicit_profile_scope": True,
        "operator_control_grants_exposed_to_browser": False,
        "operator_control_confirmation_required": True,
        "operator_control_confirmation_ttl_seconds": operator_confirmation_ttl_seconds(),
        "camera_stream_execution_enabled": stream_policy.enabled,
        "camera_stream_playback_enabled": stream_policy.playback_enabled,
        "camera_stream_execution_allowed_device_count": len(stream_policy.allowed_devices),
        "camera_stream_execution_allowed_profile_count": len(stream_policy.allowed_profiles),
        "camera_stream_execution_permit_ttl_seconds": stream_policy.permit_ttl_seconds,
        "camera_stream_execution_permit_max_ttl_seconds": stream_policy.maximum_permit_ttl_seconds,
        "camera_stream_execution_requires_operator_session": stream_policy.operator_session_required,
        "camera_stream_execution_requires_csrf": stream_policy.csrf_required,
        "camera_stream_execution_permits_single_use": stream_policy.single_use_permits,
        "camera_stream_execution_permits_memory_only": stream_policy.memory_only_permits,
        "camera_stream_execution_restart_invalidates_permits": stream_policy.restart_invalidates_permits,
        "camera_stream_execution_playback_surface_exposed": stream_policy.playback_surface_exposed,
        "camera_stream_execution_bounded_seconds": stream_policy.bounded_execution_seconds,
        "camera_stream_execution_target_media_buffers": stream_policy.target_media_buffers,
        "camera_stream_execution_latency_ms": stream_policy.latency_ms,
    }


@app.post("/operator/pair")
async def operator_pair(request: Request, response: Response, payload: OperatorPairRequest) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    client_host = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    try:
        issued = operator_sessions.consume_pairing_token(
            payload.token, scheme=request.url.scheme, client_host=client_host, user_agent=user_agent
        )
    except OperatorSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    policy = current_operator_session_policy()
    response.set_cookie(
        key=OPERATOR_COOKIE_NAME, value=issued.cookie_value,
        max_age=issued.ttl_seconds, httponly=True, samesite="strict",
        secure=request.url.scheme == "https", path="/",
    )
    return {
        "authenticated": True,
        "expires_at": issued.expires_at,
        "csrf_token": issued.csrf_token,
        "csrf_header": OPERATOR_CSRF_HEADER,
    }


def _require_unified_inventory_reader(request: Request) -> None:
    # Feature is deliberately opt-in, with the same cookie, TLS, client binding
    # and expiry protections as the existing operator session.
    if not unified_inventory_enabled():
        raise HTTPException(status_code=503, detail="Unified inventory is not enabled.")
    state = operator_sessions.verify(
        request.cookies.get(OPERATOR_COOKIE_NAME),
        scheme=request.url.scheme,
        client_host=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    if not state.authenticated:
        raise HTTPException(status_code=403, detail="An authenticated operator session is required.")


@app.get("/operator/unified-inventory", response_model=None)
async def unified_inventory_read(request: Request, response: Response) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Vary"] = "Cookie"
    response.headers["X-Content-Type-Options"] = "nosniff"
    _require_unified_inventory_reader(request)
    try:
        ha_devices, ha_entities = read_ha_registries(unified_inventory_storage())
        pi_devices = [d.model_dump(mode="json") for d in await registry.list_devices()]
        return build_unified_inventory(pi_devices, ha_devices, ha_entities)
    except (OSError, ValueError, KeyError, TypeError, UnicodeError) as exc:
        # Never leak local filesystem paths or registry content to the client.
        raise HTTPException(status_code=503, detail="Unified inventory source unavailable.") from exc


@app.get("/operator/unified-inventory/view", include_in_schema=False)
async def unified_inventory_view(request: Request) -> FileResponse:
    _require_unified_inventory_reader(request)
    return FileResponse(
        STATIC_DIR / "unified-inventory.html",
        headers={
            "Cache-Control": "no-store, private",
            "Vary": "Cookie",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": (
                "default-src 'none'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; img-src 'self'; base-uri 'none'; "
                "form-action 'none'; frame-ancestors 'none'"
            ),
        },
    )


@app.get("/operator/session")
async def operator_session_status(request: Request, response: Response) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    client_host = request.client.host if request.client else None
    status = operator_sessions.verify(
        request.cookies.get(OPERATOR_COOKIE_NAME), scheme=request.url.scheme,
        client_host=client_host, user_agent=request.headers.get("user-agent"),
    )
    payload = status.model_dump(mode="json")
    if status.authenticated:
        recovered_csrf = operator_sessions.csrf_for_session(
            request.cookies.get(OPERATOR_COOKIE_NAME),
            scheme=request.url.scheme,
            client_host=client_host,
            user_agent=request.headers.get("user-agent"),
        )
        if recovered_csrf:
            payload["csrf_token"] = recovered_csrf
            payload["csrf_header"] = OPERATOR_CSRF_HEADER
    return payload


@app.post("/operator/logout")
async def operator_logout(
    request: Request, response: Response,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    cookie_value = request.cookies.get(OPERATOR_COOKIE_NAME)
    client_host = request.client.host if request.client else None
    status = operator_sessions.verify(
        cookie_value, scheme=request.url.scheme, client_host=client_host,
        user_agent=request.headers.get("user-agent"), csrf_token=csrf_token, require_csrf=True,
    )
    if not status.authenticated:
        raise HTTPException(status_code=403, detail=status.reason)
    operator_sessions.revoke(cookie_value)
    response.delete_cookie(OPERATOR_COOKIE_NAME, path="/")
    return {"authenticated": False}


@app.put("/operator/devices/{device_id}/area")
async def operator_set_device_area(
    device_id: str, request_body: OperatorAreaRequest, request: Request,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    _require_operator_session(request, csrf_token)
    try:
        updated = await registry.set_area(device_id, request_body.area)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Device not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"device_id": updated.id, "device_name": updated.display_name, "area": updated.area}


@app.get("/state-providers")
async def state_providers() -> list[dict[str, object]]:
    return state_provider_catalog()


@app.get("/kasa-credential-status")
async def kasa_credential_status() -> dict[str, object]:
    return current_kasa_credential_status().model_dump(mode="json")


@app.get("/lg-webos-credential-status")
async def lg_webos_credential_status() -> dict[str, object]:
    return current_lg_webos_credential_status().model_dump(mode="json")


@app.get("/devices/{device_id}/providers/{provider_id}/state")
async def provider_state(
    device_id: str, provider_id: str,
    timeout: float = Query(default=3.0, ge=0.5, le=10.0),
) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id != device_id:
            continue
        try:
            provider_read = await read_state_provider(
                item, provider_id, timeout=timeout
            )
        except StateProviderNotImplemented as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except KasaCredentialsNotConfigured as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except KasaReadFailure as exc:
            raise HTTPException(status_code=502, detail=exc.as_dict()) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        snapshot = await _publish_provider_read(item.id, provider_read)
        state_payload = provider_read.state.model_dump(mode="json")
        return {
            "provider_id": provider_read.provider_id,
            "state": state_payload,
            "normalized_values": provider_read.normalized_values,
            "live_state": snapshot,
        }
    raise HTTPException(status_code=404, detail="Device not found")


@app.get("/devices/{device_id}/kasa-state")
async def kasa_state(device_id: str, timeout: float = Query(default=3.0, ge=0.5, le=10.0)) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id != device_id:
            continue
        try:
            provider_read = await read_state_provider(
                item, "kasa-local", timeout=timeout
            )
        except KasaCredentialsNotConfigured as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except KasaReadFailure as exc:
            raise HTTPException(status_code=502, detail=exc.as_dict()) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await _publish_provider_read(item.id, provider_read)
        return provider_read.state.model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.get("/control-inventory")
async def control_inventory() -> dict[str, object]:
    devices = await registry.list_devices()
    return build_fleet_control_inventory(devices).model_dump(mode="json")


@app.get("/areas")
async def area_inventory() -> dict[str, object]:
    devices = await registry.list_devices()
    return build_area_inventory(devices).model_dump(mode="json")


async def _control_review_payload() -> dict[str, object]:
    devices = await registry.list_devices()
    snapshots = {item.device_id: item for item in await live_state.list()}
    queue = build_control_review_queue(devices, snapshots)
    decisions = STORE.control_review_decisions(latest_only=True, limit=5000)
    return decorate_control_review_queue(queue, decisions)


@app.get("/control-review-candidates")
async def control_review_candidates() -> dict[str, object]:
    return await _control_review_payload()


@app.get("/control-review-decisions")
async def control_review_decisions(
    latest_only: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=5000),
) -> dict[str, object]:
    records = STORE.control_review_decisions(latest_only=latest_only, limit=limit)
    return {
        "count": len(records),
        "latest_only": latest_only,
        "records": records,
        "profile_creation_performed": False,
        "control_authority_granted": False,
    }


@app.get("/control-profile-proposals")
async def control_profile_proposals() -> dict[str, object]:
    devices = await registry.list_devices()
    snapshots = {item.device_id: item for item in await live_state.list()}
    queue = build_control_review_queue(devices, snapshots)
    decisions = STORE.control_review_decisions(latest_only=True, limit=5000)
    return build_reviewed_profile_proposals(queue, decisions).model_dump(mode="json")


@app.get("/control-profile-target-contracts")
async def control_profile_target_contracts() -> dict[str, object]:
    devices = await registry.list_devices()
    snapshots = {item.device_id: item for item in await live_state.list()}
    queue = build_control_review_queue(devices, snapshots)
    decisions = STORE.control_review_decisions(latest_only=True, limit=5000)
    proposals = build_reviewed_profile_proposals(queue, decisions)
    return build_proposal_target_contracts(proposals, devices).model_dump(mode="json")


@app.post("/control-profile-target-contracts/{proposal_id}/validate")
async def validate_control_profile_target(
    proposal_id: str, request_body: ProposalTargetValidationRequest,
) -> dict[str, object]:
    devices = await registry.list_devices()
    snapshots = {item.device_id: item for item in await live_state.list()}
    queue = build_control_review_queue(devices, snapshots)
    decisions = STORE.control_review_decisions(latest_only=True, limit=5000)
    proposals = build_reviewed_profile_proposals(queue, decisions)
    contracts = build_proposal_target_contracts(proposals, devices)
    contract = next((item for item in contracts.contracts if item.proposal_id == proposal_id), None)
    if contract is None:
        raise HTTPException(status_code=404, detail="Current reviewed profile proposal target contract not found")
    return validate_proposal_target(contract, request_body.parameters).model_dump(mode="json")


@app.get("/inactive-control-profiles")
async def inactive_control_profiles(limit: int = Query(default=1000, ge=1, le=5000)) -> dict[str, object]:
    records = [render_inactive_profile_record(item) for item in STORE.inactive_control_profiles(limit=limit)]
    return {
        "count": len(records), "profiles": records, "all_inactive": True,
        "activation_supported": False, "control_authority_granted": False,
    }


@app.get("/inactive-control-profile-readiness")
async def inactive_control_profile_readiness() -> dict[str, object]:
    devices = await registry.list_devices()
    snapshots = {item.device_id: item for item in await live_state.list()}
    queue = build_control_review_queue(devices, snapshots)
    decisions = STORE.control_review_decisions(latest_only=True, limit=5000)
    proposals = build_reviewed_profile_proposals(queue, decisions)
    contracts = build_proposal_target_contracts(proposals, devices)
    records = STORE.inactive_control_profiles(limit=5000)
    return assess_inactive_profile_readiness(records, proposals, contracts).model_dump(mode="json")


@app.get("/inactive-control-profile-activation-prerequisites")
async def inactive_control_profile_activation_prerequisites() -> dict[str, object]:
    devices = await registry.list_devices()
    snapshots = {item.device_id: item for item in await live_state.list()}
    queue = build_control_review_queue(devices, snapshots)
    decisions = STORE.control_review_decisions(latest_only=True, limit=5000)
    proposals = build_reviewed_profile_proposals(queue, decisions)
    contracts = build_proposal_target_contracts(proposals, devices)
    records = STORE.inactive_control_profiles(limit=5000)
    readiness = assess_inactive_profile_readiness(records, proposals, contracts)
    activation_decisions = STORE.inactive_profile_activation_decisions(latest_only=True, limit=5000)
    return build_activation_prerequisite_contracts(
        records, readiness, activation_decisions
    ).model_dump(mode="json")


async def _current_promotion_proposals():
    devices = await registry.list_devices()
    snapshots = {item.device_id: item for item in await live_state.list()}
    queue = build_control_review_queue(devices, snapshots)
    decisions = STORE.control_review_decisions(latest_only=True, limit=5000)
    proposals = build_reviewed_profile_proposals(queue, decisions)
    contracts = build_proposal_target_contracts(proposals, devices)
    records = STORE.inactive_control_profiles(limit=5000)
    readiness = assess_inactive_profile_readiness(records, proposals, contracts)
    activation_decisions = STORE.inactive_profile_activation_decisions(latest_only=True, limit=5000)
    return build_executable_profile_promotion_proposals(records, readiness, activation_decisions)


@app.get("/inactive-control-profile-promotion-proposals")
async def inactive_control_profile_promotion_proposals() -> dict[str, object]:
    return (await _current_promotion_proposals()).model_dump(mode="json")


@app.get("/inactive-control-profile-promotion-records")
async def inactive_control_profile_promotion_records(
    limit: int = Query(default=1000, ge=1, le=5000),
) -> dict[str, object]:
    records = [render_inert_promotion_record(item) for item in STORE.inert_promotion_records(limit=limit)]
    return {
        "count": len(records), "records": records, "append_only": True,
        "executable_registry_linked": False, "promotion_supported": False,
        "promotion_performed": False, "activation_supported": False,
        "control_authority_granted": False,
    }


async def _current_promotion_record_readiness():
    proposals = await _current_promotion_proposals()
    records = STORE.inert_promotion_records(limit=5000)
    return records, assess_inert_promotion_record_readiness(records, proposals)


@app.get("/inactive-control-profile-promotion-record-readiness")
async def inactive_control_profile_promotion_record_readiness() -> dict[str, object]:
    _, readiness = await _current_promotion_record_readiness()
    return readiness.model_dump(mode="json")


async def _current_executable_registration_context():
    records, readiness = await _current_promotion_record_readiness()
    preliminary = build_executable_profile_registration_contracts(
        records, readiness,
        explicit_operator_authorization_supported=True,
        dynamic_registry_available=True,
    )
    snapshots = {item.device_id: item for item in await live_state.list()}
    bindings = bind_executable_profile_runtime_baselines(preliminary, snapshots)
    status = {
        item.promotion_record_id: (
            item.binding_ready,
            "Fresh normalized runtime baseline is bound transiently."
            if item.binding_ready
            else " ".join(item.blockers) or "Runtime baseline binding is not ready.",
        )
        for item in bindings.bindings
    }
    contracts = build_executable_profile_registration_contracts(
        records, readiness, baseline_status=status,
        explicit_operator_authorization_supported=True,
        dynamic_registry_available=True,
    )
    return contracts, bindings


@app.get("/inactive-control-profile-executable-registration-contracts")
async def inactive_control_profile_executable_registration_contracts() -> dict[str, object]:
    contracts, _ = await _current_executable_registration_context()
    return contracts.model_dump(mode="json")


@app.get("/inactive-control-profile-runtime-baseline-bindings")
async def inactive_control_profile_runtime_baseline_bindings() -> dict[str, object]:
    _, bindings = await _current_executable_registration_context()
    return bindings.model_dump(mode="json")

@app.get("/dynamic-executable-profiles")
async def dynamic_executable_profiles(
    limit: int = Query(default=1000, ge=1, le=5000),
) -> dict[str, object]:
    return build_dynamic_executable_profile_registry_view(
        STORE.dynamic_executable_profiles(limit=limit)
    ).model_dump(mode="json")


async def _current_dynamic_executable_profile_readiness():
    contracts, bindings = await _current_executable_registration_context()
    return assess_dynamic_executable_profile_readiness(
        STORE.dynamic_executable_profiles(limit=5000), contracts, bindings
    )


@app.get("/dynamic-executable-profile-readiness")
async def dynamic_executable_profile_readiness() -> dict[str, object]:
    return (await _current_dynamic_executable_profile_readiness()).model_dump(mode="json")


def _dynamic_execution_safety(readiness):
    policy = current_control_policy()
    broker = current_operator_control_policy()
    lease = current_operator_control_lease()
    control_auth = authorize("control", None)
    adapters = {item.adapter_id for item in readiness.profiles}
    return {
        "physical_control_enabled": policy.enabled,
        "control_scopes_empty": not (policy.allowed_devices or policy.allowed_adapters or policy.allowed_operations),
        "operator_broker_enabled": broker.enabled,
        "operator_lease_active": lease.active,
        "control_credential_configured": control_auth.configured,
        "provider_executor_enabled_by_adapter": {
            adapter_id: control_executor_enabled(adapter_id) for adapter_id in adapters
        },
    }


async def _current_dynamic_execution_link_contracts():
    readiness = await _current_dynamic_executable_profile_readiness()
    safety = _dynamic_execution_safety(readiness)
    contracts = build_dynamic_execution_link_contracts(
        readiness, **safety,
        explicit_operator_authorization_supported=True,
        audited_lookup_link_available=True, audited_unlink_available=True,
        linked_profile_ids=linked_safe_control_profile_ids(),
    )
    return readiness, contracts, safety


async def _current_dynamic_link_reconciliation():
    readiness = await _current_dynamic_executable_profile_readiness()
    safety = _dynamic_execution_safety(readiness)
    latest_events = STORE.dynamic_execution_link_events(latest_only=True, limit=5000)
    ledger_state = latest_link_state(latest_events)
    ledger_linked = {
        profile_id for profile_id, event in ledger_state.items()
        if event.action == "linked"
    }
    assessment = assess_dynamic_link_reconciliation(
        readiness,
        runtime_linked_profile_ids=linked_safe_control_profile_ids(),
        ledger_linked_profile_ids=ledger_linked,
        **safety,
    )
    return readiness, assessment, safety, ledger_state


async def _current_dynamic_execution_lifecycle():
    readiness, reconciliation, safety, _ledger = await _current_dynamic_link_reconciliation()
    contracts = build_dynamic_execution_link_contracts(
        readiness, **safety,
        explicit_operator_authorization_supported=True,
        audited_lookup_link_available=True, audited_unlink_available=True,
        linked_profile_ids=linked_safe_control_profile_ids(),
    )
    return build_dynamic_execution_lifecycle(
        STORE.dynamic_executable_profiles(limit=5000), readiness, contracts, reconciliation
    )


def _current_dynamic_physical_transition_states():
    link_rows = STORE.dynamic_execution_link_events(latest_only=True, limit=5000)
    current_links = latest_link_state(link_rows)
    transition_rows = STORE.dynamic_physical_transition_events(latest_only=True, limit=5000)
    states = current_transition_states(transition_rows, current_links)
    return states, current_links


async def _current_dynamic_physical_control_transition_prerequisites():
    lifecycle = await _current_dynamic_execution_lifecycle()
    readiness = await _current_dynamic_executable_profile_readiness()
    safety = _dynamic_execution_safety(readiness)
    states, _current_links = _current_dynamic_physical_transition_states()
    return build_dynamic_physical_control_transition_contracts(
        lifecycle, **safety,
        explicit_transition_authorization_supported=True,
        audited_quarantine_release_available=True,
        audited_activation_state_available=False,
        transition_authorized_by_profile={
            profile_id: state.transition_authorized for profile_id, state in states.items()
        },
        quarantine_release_by_profile={
            profile_id: state.quarantine_release_recorded for profile_id, state in states.items()
        },
    )


async def _rehydrate_dynamic_execution_lookup() -> list[str]:
    clear_linked_safe_control_profiles()
    readiness = await _current_dynamic_executable_profile_readiness()
    safety = _dynamic_execution_safety(readiness)
    common_unsafe = bool(
        safety["physical_control_enabled"]
        or not safety["control_scopes_empty"]
        or safety["operator_broker_enabled"]
        or safety["operator_lease_active"]
        or safety["control_credential_configured"]
    )
    if common_unsafe:
        return []
    latest_events = STORE.dynamic_execution_link_events(latest_only=True, limit=5000)
    records = {item["profile_id"]: item for item in STORE.dynamic_executable_profiles(limit=5000)}
    readiness_by_id = {item.profile_id: item for item in readiness.profiles}
    restored: list[str] = []
    for event in latest_events:
        profile_id = str(event.get("profile_id", ""))
        if event.get("action") != "linked":
            continue
        record = records.get(profile_id)
        current = readiness_by_id.get(profile_id)
        if record is None or current is None or not current.current:
            continue
        profile = SafeControlProfile.model_validate(record["profile"])
        if event.get("profile") != profile.model_dump(mode="json"):
            continue
        if safety["provider_executor_enabled_by_adapter"].get(profile.adapter_id, False):
            continue
        link_safe_control_profile(profile)
        restored.append(profile_id)
    return sorted(restored)


async def _revoke_dynamic_execution_link(
    profile_id: str, readiness_item, safety: dict[str, object], ledger_event,
    *, trigger: str, reason: str,
) -> dict[str, object]:
    runtime_linked = profile_id in linked_safe_control_profile_ids()
    if runtime_linked:
        profile = safe_control_profile(profile_id)
        unlink_safe_control_profile(profile_id)
    elif ledger_event is not None:
        profile = ledger_event.profile.model_copy(deep=True)
    else:
        return {"profile_id": profile_id, "revoked": False, "audit_persisted": False}
    provider_enabled = bool(
        safety["provider_executor_enabled_by_adapter"].get(profile.adapter_id, False)
    )
    event = build_dynamic_execution_link_event(
        profile, readiness_item, action="unlinked", recorded_at=utcnow().isoformat(),
        physical_control_enabled=bool(safety["physical_control_enabled"]),
        control_scopes_empty=bool(safety["control_scopes_empty"]),
        operator_broker_enabled=bool(safety["operator_broker_enabled"]),
        operator_lease_active=bool(safety["operator_lease_active"]),
        control_credential_configured=bool(safety["control_credential_configured"]),
        provider_executor_enabled=provider_enabled,
        actor="reconciler", reason=f"{trigger}: {reason}",
    ).model_dump(mode="json")
    try:
        event_id = STORE.save_dynamic_execution_link_event(event)
        event["event_id"] = event_id
        audit_persisted = True
    except Exception as exc:
        event_id = None
        audit_persisted = False
        await events.publish(
            "control.dynamic_execution_lookup_reconcile_audit_failed",
            {"profile_id": profile_id, "trigger": trigger, "error_type": type(exc).__name__},
        )
    await events.publish(
        "control.dynamic_execution_lookup_reconciled",
        {
            "profile_id": profile_id, "trigger": trigger, "reason": reason,
            "event_id": event_id, "audit_persisted": audit_persisted,
        },
    )
    return {
        "profile_id": profile_id, "revoked": True,
        "audit_persisted": audit_persisted, "event_id": event_id,
    }


async def _reconcile_dynamic_execution_links(trigger: str) -> dict[str, object]:
    readiness, assessment, safety, ledger_state = await _current_dynamic_link_reconciliation()
    readiness_by_id = {item.profile_id: item for item in readiness.profiles}
    revocations: list[dict[str, object]] = []
    for item in assessment.items:
        if not (item.should_revoke_runtime or item.should_close_ledger):
            continue
        reason = "; ".join(item.reasons) or "Dynamic execution-link reconciliation failed closed."
        revocations.append(await _revoke_dynamic_execution_link(
            item.profile_id,
            readiness_by_id.get(item.profile_id),
            safety,
            ledger_state.get(item.profile_id),
            trigger=trigger,
            reason=reason,
        ))
    return {
        "assessment": assessment.model_dump(mode="json"),
        "revocation_count": len(revocations),
        "revocations": revocations,
        "fail_closed_only": True,
        "can_create_links": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


async def _require_current_dynamic_link(profile_id: str) -> None:
    if profile_id not in linked_safe_control_profile_ids():
        return
    result = await _reconcile_dynamic_execution_links("request_guard")
    if profile_id not in linked_safe_control_profile_ids():
        raise HTTPException(
            status_code=409,
            detail="Linked dynamic profile was revoked by fail-closed reconciliation.",
        )

async def _dynamic_execution_link_reconciliation_loop() -> None:
    interval = max(5.0, min(30.0, LIVE_STATE_REFRESH_INTERVAL))
    await asyncio.sleep(min(5.0, interval))
    while True:
        try:
            await _reconcile_dynamic_execution_links("periodic")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await events.publish(
                "control.dynamic_execution_lookup_reconcile_failed",
                {"error_type": type(exc).__name__},
            )
        await asyncio.sleep(interval)


@app.get("/dynamic-executable-profile-execution-link-reconciliation")
async def dynamic_executable_profile_execution_link_reconciliation() -> dict[str, object]:
    _readiness, assessment, _safety, _ledger = await _current_dynamic_link_reconciliation()
    return assessment.model_dump(mode="json")


@app.get("/dynamic-executable-profile-execution-lifecycle")
async def dynamic_executable_profile_execution_lifecycle() -> dict[str, object]:
    return (await _current_dynamic_execution_lifecycle()).model_dump(mode="json")


@app.get("/dynamic-executable-profile-physical-control-prerequisites")
async def dynamic_executable_profile_physical_control_prerequisites() -> dict[str, object]:
    return (await _current_dynamic_physical_control_transition_prerequisites()).model_dump(mode="json")


@app.get("/dynamic-executable-profile-physical-control-transition-events")
async def dynamic_executable_profile_physical_control_transition_events(
    latest_only: bool = Query(default=True),
    limit: int = Query(default=1000, ge=1, le=5000),
) -> dict[str, object]:
    rows = STORE.dynamic_physical_transition_events(latest_only=latest_only, limit=limit)
    return build_dynamic_physical_control_transition_ledger_view(rows).model_dump(mode="json")


@app.get("/dynamic-executable-profile-physical-control-transition-state")
async def dynamic_executable_profile_physical_control_transition_state() -> dict[str, object]:
    states, _current_links = _current_dynamic_physical_transition_states()
    rendered = sorted(
        (state.model_dump(mode="json") for state in states.values()),
        key=lambda item: item["profile_id"],
    )
    return {
        "state_count": len(rendered), "states": rendered,
        "runtime_quarantine_enforced": True,
        "physical_control_transition_performed": False,
        "control_authority_granted": False,
    }


@app.get("/dynamic-executable-profile-execution-link-prerequisites")
async def dynamic_executable_profile_execution_link_prerequisites() -> dict[str, object]:
    _readiness, contracts, _safety = await _current_dynamic_execution_link_contracts()
    return contracts.model_dump(mode="json")


@app.get("/dynamic-executable-profile-execution-links")
async def dynamic_executable_profile_execution_links(
    latest_only: bool = True, limit: int = Query(default=1000, ge=1, le=5000),
) -> dict[str, object]:
    rows = STORE.dynamic_execution_link_events(latest_only=latest_only, limit=limit)
    return build_dynamic_execution_link_ledger_view(rows).model_dump(mode="json")


@app.post("/operator/dynamic-executable-profiles")
async def operator_register_dynamic_executable_profile(
    request_body: DynamicExecutableProfileRegistrationRequest,
    request: Request,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    _require_operator_session(request, csrf_token)
    contracts, bindings = await _current_executable_registration_context()
    contract = next((
        item for item in contracts.contracts
        if item.registration_contract_id == request_body.registration_contract_id
    ), None)
    if contract is None:
        raise HTTPException(status_code=409, detail="Executable-profile registration contract is not current.")
    remaining = [
        item.reason for item in contract.prerequisites
        if item.key != "registration.explicit_operator_authorization" and not item.satisfied
    ]
    if remaining:
        raise HTTPException(status_code=409, detail=" ".join(remaining))
    binding = next((
        item for item in bindings.bindings
        if item.registration_contract_id == contract.registration_contract_id
    ), None)
    if binding is None or not binding.binding_ready:
        raise HTTPException(status_code=409, detail="Runtime baseline binding is not ready.")
    existing = STORE.dynamic_executable_profiles(limit=5000)
    if any(
        item.get("registration_contract_id") == contract.registration_contract_id
        or item.get("promotion_record_id") == contract.promotion_record_id
        for item in existing
    ):
        raise HTTPException(status_code=409, detail="Executable profile is already registered for this evidence.")
    record = build_dynamic_executable_profile_record(
        contract, binding, registered_at=utcnow().isoformat()
    ).model_dump(mode="json")
    STORE.save_dynamic_executable_profile(record)
    await events.publish("control.dynamic_executable_profile_registered", {
        "profile_id": record["profile_id"],
        "registration_contract_id": record["registration_contract_id"],
        "promotion_record_id": record["promotion_record_id"],
        "device_id": record["profile"]["device_id"],
        "adapter_id": record["profile"]["adapter_id"],
        "operation": record["profile"]["operation"],
    })
    return {
        "record": record,
        "executable_profile_registered": True,
        "dynamic_registry_linked": True,
        "execution_lookup_linked": False,
        "armable": False,
        "activation_supported": False,
        "control_authority_granted": False,
        "physical_control_enabled": False,
        "device_mutation_performed": False,
    }


@app.post("/operator/dynamic-executable-profiles/{profile_id}/execution-link")
async def operator_link_dynamic_executable_profile(
    profile_id: str, request: Request,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    _require_operator_session(request, csrf_token)
    readiness, contracts, safety = await _current_dynamic_execution_link_contracts()
    contract = next((item for item in contracts.contracts if item.profile_id == profile_id), None)
    readiness_item = next((item for item in readiness.profiles if item.profile_id == profile_id), None)
    if contract is None or readiness_item is None:
        raise HTTPException(status_code=404, detail="Dynamic executable profile is not registered.")
    if profile_id in linked_safe_control_profile_ids():
        raise HTTPException(status_code=409, detail="Dynamic executable profile is already linked.")
    remaining = [
        item.reason for item in contract.prerequisites
        if item.key != "link.explicit_operator_authorization" and not item.satisfied
    ]
    if remaining or not contract.execution_link_ready:
        raise HTTPException(status_code=409, detail=" ".join(remaining) or "Execution-link prerequisites are not ready.")
    raw_record = next((item for item in STORE.dynamic_executable_profiles(limit=5000) if item.get("profile_id") == profile_id), None)
    if raw_record is None:
        raise HTTPException(status_code=404, detail="Dynamic executable profile record is missing.")
    profile = SafeControlProfile.model_validate(raw_record["profile"])
    provider_enabled = safety["provider_executor_enabled_by_adapter"].get(profile.adapter_id, False)
    event = build_dynamic_execution_link_event(
        profile, readiness_item, action="linked", recorded_at=utcnow().isoformat(),
        physical_control_enabled=safety["physical_control_enabled"],
        control_scopes_empty=safety["control_scopes_empty"],
        operator_broker_enabled=safety["operator_broker_enabled"],
        operator_lease_active=safety["operator_lease_active"],
        control_credential_configured=safety["control_credential_configured"],
        provider_executor_enabled=provider_enabled,
    ).model_dump(mode="json")
    try:
        link_safe_control_profile(profile)
        event_id = STORE.save_dynamic_execution_link_event(event)
    except Exception:
        unlink_safe_control_profile(profile_id)
        raise
    event["event_id"] = event_id
    await events.publish("control.dynamic_execution_lookup_linked", {"profile_id": profile_id, "event_id": event_id})
    return {
        "event": event, "execution_lookup_linked": True,
        "physical_control_enabled": False, "control_authority_granted": False,
        "device_mutation_performed": False,
    }


@app.post("/operator/dynamic-executable-profiles/{profile_id}/execution-unlink")
async def operator_unlink_dynamic_executable_profile(
    profile_id: str, request: Request,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    _require_operator_session(request, csrf_token)
    if profile_id not in linked_safe_control_profile_ids():
        raise HTTPException(status_code=409, detail="Dynamic executable profile is not currently linked.")
    readiness = await _current_dynamic_executable_profile_readiness()
    readiness_item = next((item for item in readiness.profiles if item.profile_id == profile_id), None)
    profile = safe_control_profile(profile_id)
    safety = _dynamic_execution_safety(readiness)
    provider_enabled = safety["provider_executor_enabled_by_adapter"].get(profile.adapter_id, False)
    event = build_dynamic_execution_link_event(
        profile, readiness_item, action="unlinked", recorded_at=utcnow().isoformat(),
        physical_control_enabled=safety["physical_control_enabled"],
        control_scopes_empty=safety["control_scopes_empty"],
        operator_broker_enabled=safety["operator_broker_enabled"],
        operator_lease_active=safety["operator_lease_active"],
        control_credential_configured=safety["control_credential_configured"],
        provider_executor_enabled=provider_enabled,
    ).model_dump(mode="json")
    unlink_safe_control_profile(profile_id)
    try:
        event_id = STORE.save_dynamic_execution_link_event(event)
    except Exception:
        link_safe_control_profile(profile)
        raise
    event["event_id"] = event_id
    await events.publish("control.dynamic_execution_lookup_unlinked", {"profile_id": profile_id, "event_id": event_id})
    return {
        "event": event, "execution_lookup_linked": False,
        "physical_control_enabled": False, "control_authority_granted": False,
        "device_mutation_performed": False,
    }


@app.post("/operator/dynamic-executable-profiles/{profile_id}/physical-control-transition")
async def operator_dynamic_physical_control_transition(
    profile_id: str, request_body: DynamicPhysicalControlTransitionRequest, request: Request,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    _require_operator_session(request, csrf_token)
    action = request_body.action
    contracts = await _current_dynamic_physical_control_transition_prerequisites()
    contract = next((item for item in contracts.contracts if item.profile_id == profile_id), None)
    readiness = await _current_dynamic_executable_profile_readiness()
    safety = _dynamic_execution_safety(readiness)
    all_link_rows = STORE.dynamic_execution_link_events(latest_only=False, limit=5000)
    current_links = latest_link_state(all_link_rows)
    transition_rows = STORE.dynamic_physical_transition_events(latest_only=False, limit=5000)
    latest_transitions = latest_transition_state(transition_rows)
    current_states = current_transition_states(transition_rows, current_links)
    prior_state = current_states.get(profile_id)
    latest_transition = latest_transitions.get(profile_id)
    forward = action in {"transition_authorized", "quarantine_released"}

    if forward:
        if contract is None:
            raise HTTPException(status_code=404, detail="Dynamic executable profile is not registered.")
        current_link = current_links.get(profile_id)
        if current_link is None or current_link.action != "linked" or current_link.event_id is None:
            raise HTTPException(status_code=409, detail="Dynamic executable profile is not currently linked.")
        if not contract.linked_quarantined:
            raise HTTPException(status_code=409, detail="Dynamic executable profile is not healthy and linked-quarantined.")
        raw_record = next((item for item in STORE.dynamic_executable_profiles(limit=5000) if item.get("profile_id") == profile_id), None)
        if raw_record is None:
            raise HTTPException(status_code=404, detail="Dynamic executable profile record is missing.")
        profile = SafeControlProfile.model_validate(raw_record["profile"])
        link_event = current_link
        if action == "transition_authorized" and prior_state and prior_state.transition_authorized:
            raise HTTPException(status_code=409, detail="Transition authorization is already current for this execution link.")
        if action == "quarantine_released":
            if prior_state is None or not prior_state.transition_authorized:
                raise HTTPException(status_code=409, detail="Current transition authorization is required before quarantine release.")
            if prior_state.quarantine_release_recorded:
                raise HTTPException(status_code=409, detail="Quarantine release is already recorded for this execution link.")
    else:
        if latest_transition is None:
            raise HTTPException(status_code=409, detail="No transition authorization metadata exists for this profile.")
        if action == "transition_authorization_revoked" and not latest_transition.transition_authorized:
            raise HTTPException(status_code=409, detail="Transition authorization is already revoked.")
        if action == "quarantine_restored" and not latest_transition.quarantine_release_recorded:
            raise HTTPException(status_code=409, detail="Quarantine release is not currently recorded.")
        raw_link = STORE.dynamic_execution_link_event(int(latest_transition.link_event_id))
        if raw_link is None:
            raise HTTPException(status_code=409, detail="Bound execution-link evidence is unavailable for audit closure.")
        from .dynamic_execution_links import DynamicExecutionLinkEvent
        link_event = DynamicExecutionLinkEvent.model_validate(raw_link)
        profile = latest_transition.profile.model_copy(deep=True)

    provider_enabled = bool(safety["provider_executor_enabled_by_adapter"].get(profile.adapter_id, False))
    event_contract = contract if forward else None
    try:
        event = build_dynamic_physical_control_transition_event(
            profile, event_contract, link_event, action=action, recorded_at=utcnow().isoformat(),
            physical_control_enabled=bool(safety["physical_control_enabled"]),
            control_scopes_empty=bool(safety["control_scopes_empty"]),
            operator_broker_enabled=bool(safety["operator_broker_enabled"]),
            operator_lease_active=bool(safety["operator_lease_active"]),
            control_credential_configured=bool(safety["control_credential_configured"]),
            provider_executor_enabled=provider_enabled, prior_state=prior_state, note=request_body.note,
        ).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    event_id = STORE.save_dynamic_physical_transition_event(event)
    event["event_id"] = event_id
    states, _links = _current_dynamic_physical_transition_states()
    current_state = states.get(profile_id)
    await events.publish("control.dynamic_physical_transition_metadata_recorded", {
        "profile_id": profile_id, "event_id": event_id, "action": action,
        "link_event_id": event["link_event_id"],
    })
    return {
        "event": event,
        "current_state": current_state.model_dump(mode="json") if current_state else None,
        "runtime_quarantine_enforced": True,
        "physical_control_transition_performed": False,
        "physical_control_enabled": bool(safety["physical_control_enabled"]),
        "control_authority_granted": False,
        "device_mutation_performed": False,
    }


@app.post("/operator/inactive-control-profile-promotion-records")
async def operator_record_inert_promotion(
    request_body: InertPromotionRecordRequest,
    request: Request,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    _require_operator_session(request, csrf_token)
    proposal_set = await _current_promotion_proposals()
    proposal = next((item for item in proposal_set.proposals if item.promotion_proposal_id == request_body.promotion_proposal_id), None)
    if proposal is None:
        raise HTTPException(status_code=409, detail="Promotion proposal is not current and explicitly approved.")
    if any(item.get("promotion_proposal_id") == proposal.promotion_proposal_id for item in STORE.inert_promotion_records(limit=5000)):
        raise HTTPException(status_code=409, detail="Promotion proposal is already recorded.")
    record = build_inert_promotion_record(proposal, recorded_at=utcnow().isoformat()).model_dump(mode="json")
    STORE.save_inert_promotion_record(record)
    await events.publish("control.inert_promotion_recorded", {
        "record_id": record["record_id"], "promotion_proposal_id": proposal.promotion_proposal_id,
        "inactive_profile_id": proposal.inactive_profile_id, "device_id": proposal.device_id,
        "adapter_id": proposal.adapter_id, "operation": proposal.operation,
    })
    return {
        "record": render_inert_promotion_record(record), "promotion_recorded": True,
        "executable_profile_registered": False, "executable_registry_linked": False,
        "promotion_performed": False, "activation_performed": False,
        "control_authority_granted": False, "device_mutation_performed": False,
    }


@app.get("/inactive-control-profile-activation-decisions")
async def inactive_control_profile_activation_decisions(
    latest_only: bool = Query(default=False), limit: int = Query(default=1000, ge=1, le=5000),
) -> dict[str, object]:
    records = STORE.inactive_profile_activation_decisions(latest_only=latest_only, limit=limit)
    return {
        "count": len(records), "decisions": records, "append_only": True,
        "activation_performed": False, "promotion_performed": False,
        "control_authority_granted": False,
    }


@app.post("/operator/inactive-control-profile-activation-decisions")
async def operator_record_inactive_profile_activation_decision(
    request_body: InactiveProfileActivationDecisionRequest,
    request: Request,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    _require_operator_session(request, csrf_token)
    profiles = STORE.inactive_control_profiles(limit=5000)
    profile = next((item for item in profiles if item.get("profile_id") == request_body.profile_id), None)
    if profile is None:
        raise HTTPException(status_code=404, detail="Inactive control profile not found")
    fingerprint = activation_decision_fingerprint(profile)
    if request_body.evidence_fingerprint != fingerprint:
        raise HTTPException(
            status_code=409,
            detail="Activation approval evidence changed; refresh before recording a decision.",
        )
    if request_body.decision == "approved":
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await live_state.list()}
        queue = build_control_review_queue(devices, snapshots)
        review_decisions = STORE.control_review_decisions(latest_only=True, limit=5000)
        proposals = build_reviewed_profile_proposals(queue, review_decisions)
        contracts = build_proposal_target_contracts(proposals, devices)
        readiness = assess_inactive_profile_readiness(profiles, proposals, contracts)
        current = next((item for item in readiness.profiles if item.profile_id == request_body.profile_id), None)
        if current is None or not current.current:
            raise HTTPException(
                status_code=409,
                detail="Inactive control profile is not currently ready for activation approval.",
            )
    note = str(request_body.note or "").strip() or None
    decision_id = STORE.save_inactive_profile_activation_decision(
        profile_id=str(profile["profile_id"]), proposal_id=str(profile["proposal_id"]),
        decision=request_body.decision, evidence_fingerprint=fingerprint,
        evidence=activation_decision_evidence(profile), note=note,
    )
    await events.publish("control.inactive_profile_activation_review_recorded", {
        "decision_id": decision_id, "profile_id": profile["profile_id"],
        "proposal_id": profile["proposal_id"], "decision": request_body.decision,
    })
    history = STORE.inactive_profile_activation_decisions(latest_only=False, limit=5000)
    record = next(item for item in history if item["id"] == decision_id)
    return {
        "decision": record, "activation_approval_recorded": True,
        "activation_performed": False, "promotion_performed": False,
        "control_authority_granted": False, "device_mutation_performed": False,
    }


@app.post("/operator/inactive-control-profiles")
async def operator_register_inactive_control_profile(
    request_body: InactiveControlProfileRegistrationRequest,
    request: Request,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    _require_operator_session(request, csrf_token)
    devices = await registry.list_devices()
    snapshots = {item.device_id: item for item in await live_state.list()}
    queue = build_control_review_queue(devices, snapshots)
    decisions = STORE.control_review_decisions(latest_only=True, limit=5000)
    proposal_set = build_reviewed_profile_proposals(queue, decisions)
    proposal = next((item for item in proposal_set.proposals if item.proposal_id == request_body.proposal_id), None)
    if proposal is None:
        raise HTTPException(status_code=409, detail="Reviewed profile proposal is not currently approved and current.")
    if any(item.get("proposal_id") == proposal.proposal_id for item in STORE.inactive_control_profiles(limit=5000)):
        raise HTTPException(status_code=409, detail="Reviewed profile proposal is already registered.")
    contracts = build_proposal_target_contracts(proposal_set, devices)
    contract = next((item for item in contracts.contracts if item.proposal_id == proposal.proposal_id), None)
    if contract is None:
        raise HTTPException(status_code=409, detail="Reviewed profile proposal target contract is not currently available.")
    try:
        parameters = validate_inactive_profile_registration(proposal, contract, request_body.target_parameters)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    profile = {
        "profile_id": inactive_profile_id(proposal, parameters),
        "proposal_id": proposal.proposal_id,
        "registered_at": utcnow().isoformat(),
        "review_decision_id": proposal.review_decision_id,
        "evidence_fingerprint": proposal.evidence_fingerprint,
        "device_id": proposal.device_id, "device_name": proposal.device_name,
        "adapter_id": proposal.adapter_id, "operation": proposal.operation,
        "protocol": proposal.protocol, "state_provider_id": proposal.state_provider_id,
        "expected_ip": proposal.expected_ip, "expected_mac": proposal.expected_mac,
        "expected_model": proposal.expected_model,
        "required_capabilities": proposal.required_capabilities,
        "required_state_keys": proposal.required_state_keys,
        "target_parameters": parameters,
        "recovery_shape": [item.model_dump(mode="json") for item in proposal.recovery_shape],
        "active": False, "armed": False, "activation_supported": False,
        "control_authority_granted": False,
    }
    STORE.save_inactive_control_profile(profile)
    await events.publish("control.inactive_profile_registered", {
        "profile_id": profile["profile_id"], "proposal_id": proposal.proposal_id,
        "device_id": proposal.device_id, "adapter_id": proposal.adapter_id,
        "operation": proposal.operation,
    })
    return {
        "profile": render_inactive_profile_record(profile),
        "inactive_profile_registered": True, "activation_performed": False,
        "control_authority_granted": False,
    }


@app.post("/operator/control-review-decisions")
async def operator_record_control_review_decision(
    request_body: ControlReviewDecisionRequest,
    request: Request,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    _require_operator_session(request, csrf_token)
    devices = await registry.list_devices()
    snapshots = {item.device_id: item for item in await live_state.list()}
    queue = build_control_review_queue(devices, snapshots)
    candidate = next((
        item for item in queue.candidates
        if item.device_id == request_body.device_id
        and item.adapter_id == request_body.adapter_id
        and item.operation == request_body.operation
    ), None)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Control review candidate not found")
    fingerprint = candidate_review_fingerprint(candidate)
    if request_body.evidence_fingerprint != fingerprint:
        raise HTTPException(
            status_code=409,
            detail="Control review evidence changed; refresh the candidate before recording a decision.",
        )
    if request_body.decision == "approved" and not candidate.ready_for_review:
        raise HTTPException(
            status_code=409,
            detail="Control review candidate is not currently ready for approval.",
        )
    note = str(request_body.note or "").strip() or None
    decision_id = STORE.save_control_review_decision(
        device_id=candidate.device_id,
        device_name=candidate.device_name,
        adapter_id=candidate.adapter_id,
        operation=candidate.operation,
        decision=request_body.decision,
        evidence_fingerprint=fingerprint,
        evidence=candidate_review_evidence(candidate),
        note=note,
    )
    await events.publish(
        "control.review_recorded",
        {
            "decision_id": decision_id,
            "device_id": candidate.device_id,
            "adapter_id": candidate.adapter_id,
            "operation": candidate.operation,
            "decision": request_body.decision,
        },
    )
    records = STORE.control_review_decisions(latest_only=False, limit=5000)
    record = next(item for item in records if item["id"] == decision_id)
    refreshed = await _control_review_payload()
    rendered_candidate = next(
        item for item in refreshed["candidates"]
        if item["device_id"] == candidate.device_id
        and item["adapter_id"] == candidate.adapter_id
        and item["operation"] == candidate.operation
    )
    return {
        "record": record,
        "candidate": rendered_candidate,
        "device_mutation_performed": False,
        "profile_creation_performed": False,
        "control_authority_granted": False,
    }


@app.get("/devices/{device_id}/control-catalog")
async def device_control_catalog(device_id: str) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id == device_id:
            return build_device_control_catalog(item).model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.post("/devices/{device_id}/command-plan")
async def command_plan(device_id: str, request: CommandPlanRequest) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id == device_id:
            try:
                plan = plan_device_command(item, request.operation, request.parameters)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return plan.model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.get("/control-session-profiles")
async def control_session_profiles() -> list[dict[str, object]]:
    return safe_control_profile_catalog()


@app.post("/control-session-profiles/{profile_id}/plan")
async def plan_control_session(profile_id: str) -> dict[str, object]:
    await _require_current_dynamic_link(profile_id)
    try:
        profile = safe_control_profile(profile_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    target = next((item for item in await registry.list_devices() if item.id == profile.device_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Safe-control profile device not found")
    live = await live_state.get(target.id)
    readiness = assess_control_readiness(
        target, profile.operation, profile.target_parameters, live,
        expected_ip=profile.expected_ip, expected_mac=profile.expected_mac,
    )
    try:
        session = build_safe_control_session(profile, target, readiness, live)
        return {"profile": profile.model_dump(mode="json"), "readiness": readiness.model_dump(mode="json"), "session_plannable": True, "session": session.model_dump(mode="json"), "errors": []}
    except ValueError as exc:
        return {"profile": profile.model_dump(mode="json"), "readiness": readiness.model_dump(mode="json"), "session_plannable": False, "session": None, "errors": [str(exc)]}



def _verify_operator_session(request: Request, csrf_token: str | None):
    client_host = request.client.host if request.client else None
    cookie_value = request.cookies.get(OPERATOR_COOKIE_NAME)
    status = operator_sessions.verify(
        cookie_value,
        scheme=request.url.scheme,
        client_host=client_host,
        user_agent=request.headers.get("user-agent"),
        csrf_token=csrf_token,
        require_csrf=True,
    )
    if not status.authenticated:
        raise HTTPException(status_code=403, detail=status.reason)
    if not cookie_value:
        raise HTTPException(status_code=403, detail="Operator session cookie is missing.")
    return cookie_value, status


def _require_operator_session(request: Request, csrf_token: str | None) -> str:
    return _verify_operator_session(request, csrf_token)[0]


def _require_operator_control_session(request: Request, csrf_token: str | None) -> str:
    return _require_operator_session(request, csrf_token)


async def _fresh_safe_control_state(target: DeviceRecord, provider_id: str):
    try:
        provider_read = await read_state_provider(target, provider_id, timeout=3.0)
    except StateProviderNotImplemented as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except KasaCredentialsNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except KasaReadFailure as exc:
        raise HTTPException(status_code=502, detail=exc.as_dict()) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    snapshot = await _publish_live_state(
        target.id, provider_read.provider_id,
        provider_read.normalized_values, LIVE_STATE_STALE_AFTER,
    )
    return provider_read, snapshot


def _operator_prepare_minimum_lease_seconds() -> int:
    return operator_confirmation_ttl_seconds() + 5


async def _build_operator_safe_session(profile_id: str, *, minimum_lease_seconds: int = 1):
    await _require_current_dynamic_link(profile_id)
    broker_decision = evaluate_operator_control_authorization(profile_id)
    if not broker_decision.profile_registered:
        raise HTTPException(status_code=404, detail="Safe-control profile is not registered.")
    if not broker_decision.allowed:
        raise HTTPException(status_code=403, detail="; ".join(broker_decision.reasons))
    if broker_decision.lease_remaining_seconds < minimum_lease_seconds:
        raise HTTPException(
            status_code=403,
            detail=(
                f"Safe-control lease has {broker_decision.lease_remaining_seconds}s remaining; "
                f"at least {minimum_lease_seconds}s is required to start this operator action."
            ),
        )

    profile = safe_control_profile(profile_id)
    target = next((item for item in await registry.list_devices() if item.id == profile.device_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Safe-control profile device not found")

    provider_id = profile.state_provider_id or profile.adapter_id
    _provider_read, fresh_live = await _fresh_safe_control_state(target, provider_id)
    readiness = assess_control_readiness(
        target, profile.operation, profile.target_parameters, fresh_live,
        expected_ip=profile.expected_ip, expected_mac=profile.expected_mac,
    )
    try:
        session = build_safe_control_session(profile, target, readiness, fresh_live)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not readiness.activation_ready:
        raise HTTPException(
            status_code=409,
            detail="Safe-control activation is not ready: " + "; ".join(readiness.blockers),
        )
    control_policy = current_control_policy()
    missing_recovery = set(session.allowed_operations).difference(control_policy.allowed_operations)
    if missing_recovery:
        raise HTTPException(
            status_code=403,
            detail="Recovery operations are not explicitly enabled: " + ", ".join(sorted(missing_recovery)),
        )
    return profile, target, session, readiness


async def _execute_operator_intent(
    profile, target, operation: str, parameters: dict[str, Any], *, require_active_lease: bool = True
):
    authorization = broker_control_authorization(
        profile, operation, require_active_lease=require_active_lease
    )
    grant = control_grants.issue(
        target.id, profile.adapter_id, operation, parameters,
        authorization=authorization,
    )
    STORE.save_control_audit(
        device_id=target.id, adapter_id=profile.adapter_id,
        operation=operation, outcome="operator_grant_issued",
        detail={"profile_id": profile.profile_id, "expires_at": grant["expires_at"], "single_use": True},
    )
    consumed = control_grants.consume(
        grant["grant"], target.id, profile.adapter_id, operation, parameters,
    )
    return await execute_control_command(
        target, profile.adapter_id, operation, parameters,
        authorization=consumed,
    )


async def _recover_operator_session(profile, target, session) -> tuple[bool, list[str]]:
    errors: list[str] = []
    for command in session.recovery_commands:
        try:
            await _execute_operator_intent(
                profile, target, command.operation, command.parameters,
                require_active_lease=False,
            )
        except Exception as exc:
            errors.append(f"{command.operation}: {type(exc).__name__}")
    try:
        provider_read, _snapshot = await _fresh_safe_control_state(target, session.state_provider_id)
        values = provider_read.normalized_values
        if values.get(session.state_key) != session.baseline_value:
            errors.append(f"Baseline mismatch for {session.state_key}.")
        for key, value in session.baseline_state.items():
            if values.get(key) != value:
                errors.append(f"Baseline mismatch for {key}.")
    except Exception as exc:
        errors.append(f"baseline verification: {type(exc).__name__}")
    return not errors, errors


@app.get("/operator/control-session-profiles/{profile_id}/readiness")
async def operator_control_readiness(
    profile_id: str,
    request: Request,
    response: Response,
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    client_host = request.client.host if request.client else None
    status = operator_sessions.verify(
        request.cookies.get(OPERATOR_COOKIE_NAME),
        scheme=request.url.scheme,
        client_host=client_host,
        user_agent=request.headers.get("user-agent"),
    )
    if not status.authenticated:
        raise HTTPException(status_code=403, detail=status.reason)
    decision = evaluate_operator_control_authorization(profile_id)
    if not decision.profile_registered:
        raise HTTPException(status_code=404, detail="Safe-control profile is not registered.")
    profile = safe_control_profile(profile_id)
    required_operations = {profile.operation}
    for key, value in profile.required_state.items():
        required_operations.add(state_command(key, value).operation)
    control_policy = current_control_policy()
    recovery_scope_ready = required_operations.issubset(control_policy.allowed_operations)
    provider_executor_enabled = control_executor_enabled(profile.adapter_id)
    reasons = list(decision.reasons)
    if not provider_executor_enabled:
        reasons.append(f"Control executor is disabled by provider gate: {profile.adapter_id}")
    missing_operations = required_operations.difference(control_policy.allowed_operations)
    if missing_operations:
        reasons.append(
            "Required target/recovery operations are not explicitly enabled: "
            + ", ".join(sorted(missing_operations))
        )
    minimum_action_lease_seconds = _operator_prepare_minimum_lease_seconds()
    lease_action_window_ready = bool(
        decision.lease_active
        and decision.lease_remaining_seconds >= minimum_action_lease_seconds
    )
    if decision.lease_active and not lease_action_window_ready:
        reasons.append(
            f"Safe-control lease has {decision.lease_remaining_seconds}s remaining; "
            f"at least {minimum_action_lease_seconds}s is required to prepare a new action."
        )
    policy_ready = bool(
        decision.allowed and provider_executor_enabled and recovery_scope_ready
        and lease_action_window_ready
    )
    return {
        "profile_id": profile_id,
        "policy_ready": policy_ready,
        "broker_enabled": decision.broker_enabled,
        "profile_allowed": decision.profile_allowed,
        "control_credential_configured": decision.control_token_configured,
        "global_control_enabled": decision.global_control_enabled,
        "device_scope_allowed": decision.device_scope_allowed,
        "adapter_scope_allowed": decision.adapter_scope_allowed,
        "operation_scope_allowed": decision.operation_scope_allowed,
        "operator_control_lease_configured": decision.lease_configured,
        "operator_control_lease_active": decision.lease_active,
        "operator_control_lease_expires_at": decision.lease_expires_at,
        "operator_control_lease_remaining_seconds": decision.lease_remaining_seconds,
        "operator_control_minimum_action_lease_seconds": minimum_action_lease_seconds,
        "operator_control_lease_action_window_ready": lease_action_window_ready,
        "provider_executor_enabled": provider_executor_enabled,
        "required_operations": sorted(required_operations),
        "recovery_scope_ready": recovery_scope_ready,
        "fresh_plan_required": True,
        "reasons": reasons,
        "mutation_performed": False,
    }


@app.post("/operator/control-session-profiles/{profile_id}/prepare")
async def operator_prepare_safe_control(
    profile_id: str,
    request: Request,
    response: Response,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    operator_cookie = _require_operator_control_session(request, csrf_token)
    profile, target, session, readiness = await _build_operator_safe_session(
        profile_id, minimum_lease_seconds=_operator_prepare_minimum_lease_seconds()
    )
    issued = operator_confirmations.issue(profile_id, operator_cookie, session)
    return {
        "profile_id": profile.profile_id,
        "prepared": True,
        "confirmation": issued["confirmation"],
        "confirmation_header": OPERATOR_CONFIRMATION_HEADER,
        "expires_at": issued["expires_at"],
        "single_use": True,
        "device_id": target.id,
        "device_name": target.display_name,
        "operation": session.operation,
        "target_parameters": session.target_parameters,
        "baseline_parameters": session.baseline_parameters,
        "baseline_state": session.baseline_state,
        "recovery_commands": [item.model_dump(mode="json") for item in session.recovery_commands],
        "state_key": session.state_key,
        "baseline_value": session.baseline_value,
        "target_value": session.target_value,
        "activation_ready": readiness.activation_ready,
    }


@app.post("/operator/control-session-profiles/{profile_id}/execute")
async def operator_execute_safe_control(
    profile_id: str,
    request: Request,
    response: Response,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
    confirmation: str | None = Header(default=None, alias=OPERATOR_CONFIRMATION_HEADER),
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    operator_cookie = _require_operator_control_session(request, csrf_token)
    try:
        expected_fingerprint = operator_confirmations.consume(
            confirmation, profile_id, operator_cookie,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    profile, target, session, _readiness = await _build_operator_safe_session(profile_id)
    if safe_control_session_fingerprint(session) != expected_fingerprint:
        raise HTTPException(
            status_code=409,
            detail="Prepared safe-control state changed before execution; prepare the action again.",
        )

    try:
        result = await _execute_operator_intent(
            profile, target, session.operation, session.target_parameters,
        )
        verified_read, _verified_live = await _fresh_safe_control_state(target, session.state_provider_id)
        actual = verified_read.normalized_values.get(session.state_key)
        if actual != session.target_value:
            raise RuntimeError(
                f"Post-write verification mismatch for {session.state_key}: expected {session.target_value!r}, got {actual!r}"
            )
    except Exception as exc:
        recovered, recovery_errors = await _recover_operator_session(profile, target, session)
        STORE.save_control_audit(
            device_id=target.id, adapter_id=profile.adapter_id,
            operation=session.operation,
            outcome="operator_error_recovered" if recovered else "operator_recovery_failed",
            detail={
                "profile_id": profile.profile_id,
                "error": f"{type(exc).__name__}: {exc}",
                "recovery_errors": recovery_errors,
            },
        )
        message = (
            "Operator control execution failed; captured baseline was restored."
            if recovered else
            "Operator control execution failed and automatic baseline recovery could not be verified."
        )
        raise HTTPException(status_code=502, detail=message) from exc

    result_payload = result.model_dump(mode="json")
    STORE.save_control_audit(
        device_id=target.id, adapter_id=profile.adapter_id,
        operation=session.operation, outcome="operator_success",
        detail={"profile_id": profile.profile_id, "result": result_payload},
    )
    return {
        "profile_id": profile.profile_id,
        "executed": bool(result.executed),
        "verified": True,
        "state_key": session.state_key,
        "value": session.target_value,
        "result": result_payload,
    }


_QUICK_CONTROL_LOCKS: dict[str, asyncio.Lock] = {}
_QUICK_VERIFIED_STATE = {"power.set": "power.on", "light.set_brightness": "light.brightness"}


@app.get("/operator/quick-control")
async def operator_quick_control_inventory(request: Request, response: Response) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    status = operator_sessions.verify(
        request.cookies.get(OPERATOR_COOKIE_NAME),
        scheme=request.url.scheme,
        client_host=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    if not status.authenticated:
        raise HTTPException(status_code=403, detail=status.reason)
    blockers = quick_control_blockers()
    devices: list[dict[str, object]] = []
    if not blockers:
        for device in await registry.list_devices():
            described = describe_quick_controls(device)
            if described is None:
                continue
            snapshot = await live_state.get(device.id)
            devices.append({
                "device_id": device.id,
                "name": device.display_name,
                "area": device.area,
                **described,
                "state": {
                    key: snapshot.fields[key].value
                    for key in QUICK_STATE_KEYS if key in snapshot.fields
                },
                "state_fields": {
                    key: snapshot.fields[key].model_dump(mode="json")
                    for key in QUICK_STATE_KEYS if key in snapshot.fields
                },
            })
    return {"enabled": not blockers, "reasons": blockers, "devices": devices}


@app.post("/operator/quick-control/{device_id}")
async def operator_quick_control(
    device_id: str,
    body: QuickControlRequest,
    request: Request,
    response: Response,
    csrf_token: str | None = Header(default=None, alias=OPERATOR_CSRF_HEADER),
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    _cookie, operator_status = _verify_operator_session(request, csrf_token)
    target = next((item for item in await registry.list_devices() if item.id == device_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Device not found")
    try:
        plan = plan_device_command(target, body.operation, body.parameters)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not plan.adapter_id:
        raise HTTPException(status_code=409, detail="No adapter supports this operation for the device.")
    parameters = plan.parameters
    try:
        authorization = quick_control_authorization(target, plan.adapter_id, body.operation, operator_status)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    lock = _QUICK_CONTROL_LOCKS.setdefault(device_id, asyncio.Lock())
    async with lock:
        try:
            grant = control_grants.issue(
                target.id, plan.adapter_id, body.operation, parameters, authorization=authorization,
            )
            consumed = control_grants.consume(
                grant["grant"], target.id, plan.adapter_id, body.operation, parameters,
            )
            result = await execute_control_command(
                target, plan.adapter_id, body.operation, parameters, authorization=consumed,
            )
            if not bool(getattr(result, 'executed', False)):
                raise RuntimeError('Control executor did not confirm command execution.')
            verified = None
            state_key = _QUICK_VERIFIED_STATE.get(body.operation)
            provider_id = "kasa-local" if plan.adapter_id == "kasa-local" else None
            if provider_id and state_key:
                read, _snapshot = await _fresh_safe_control_state(target, provider_id)
                actual = read.normalized_values.get(state_key)
                expected = next(iter(parameters.values()))
                verified = actual == expected
                if not verified:
                    raise RuntimeError(f"Post-write verification mismatch for {state_key}: got {actual!r}")
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            STORE.save_control_audit(
                device_id=target.id, adapter_id=plan.adapter_id, operation=body.operation,
                outcome="operator_quick_error",
                detail={
                    'error': f'{type(exc).__name__}: {exc}', 'parameters': parameters,
                    **({'failure': exc.as_dict()} if isinstance(exc, KasaReadFailure) else {}),
                },
            )
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(status_code=502, detail=f"Device command failed ({type(exc).__name__}).") from exc
    STORE.save_control_audit(
        device_id=target.id, adapter_id=plan.adapter_id, operation=body.operation,
        outcome="operator_quick_success",
        detail={"parameters": parameters, "verified": verified},
    )
    return {
        "device_id": target.id,
        "operation": body.operation,
        "parameters": parameters,
        "executed": bool(getattr(result, "executed", True)),
        "verified": verified,
    }


@app.post("/devices/{device_id}/control-readiness")
async def control_readiness(device_id: str, request: ControlReadinessRequest) -> dict[str, object]:
    target = next((item for item in await registry.list_devices() if item.id == device_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Device not found")
    try:
        result = assess_control_readiness(
            target, request.operation, request.parameters, await live_state.get(device_id),
            expected_ip=request.expected_ip, expected_mac=request.expected_mac,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result.model_dump(mode="json")


@app.post("/devices/{device_id}/control-grant")
async def issue_control_grant(
    device_id: str,
    request: CommandPlanRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, object]:
    target = next((item for item in await registry.list_devices() if item.id == device_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Device not found")
    try:
        plan = plan_device_command(target, request.operation, request.parameters)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not plan.adapter_id:
        raise HTTPException(status_code=400, detail="No control adapter matches this command")
    decision = evaluate_control_authorization(
        device_id, plan.adapter_id, request.operation, authorization
    )
    if not decision.allowed:
        STORE.save_control_audit(
            device_id=device_id, adapter_id=plan.adapter_id,
            operation=request.operation, outcome="grant_denied",
            detail={"reasons": decision.reasons},
        )
        raise HTTPException(status_code=403, detail="; ".join(decision.reasons))
    if not plan.adapter_implemented:
        STORE.save_control_audit(
            device_id=device_id, adapter_id=plan.adapter_id,
            operation=request.operation, outcome="grant_unsupported",
            detail={"error": f"Control executor is not implemented for adapter: {plan.adapter_id}"},
        )
        raise HTTPException(status_code=501, detail=f"Control executor is not implemented for adapter: {plan.adapter_id}")
    if not control_executor_enabled(plan.adapter_id):
        STORE.save_control_audit(
            device_id=device_id, adapter_id=plan.adapter_id,
            operation=request.operation, outcome="grant_provider_disabled",
            detail={"error": f"Control executor is disabled by provider gate: {plan.adapter_id}"},
        )
        raise HTTPException(status_code=403, detail=f"Control executor is disabled by provider gate: {plan.adapter_id}")
    grant = control_grants.issue(
        device_id, plan.adapter_id, request.operation, plan.parameters,
        authorization=decision,
    )
    STORE.save_control_audit(
        device_id=device_id, adapter_id=plan.adapter_id,
        operation=request.operation, outcome="grant_issued",
        detail={"expires_at": grant["expires_at"], "single_use": True},
    )
    return grant


@app.post("/devices/{device_id}/execute")
async def execute_command(
    device_id: str,
    request: CommandPlanRequest,
    control_grant: str | None = Header(default=None, alias="X-Control-Grant"),
) -> dict[str, object]:
    target = next((item for item in await registry.list_devices() if item.id == device_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Device not found")
    try:
        plan = plan_device_command(target, request.operation, request.parameters)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not plan.adapter_id:
        raise HTTPException(status_code=400, detail="No control adapter matches this command")
    try:
        decision = control_grants.consume(
            control_grant, device_id, plan.adapter_id,
            request.operation, plan.parameters,
        )
    except PermissionError as exc:
        STORE.save_control_audit(
            device_id=device_id, adapter_id=plan.adapter_id,
            operation=request.operation, outcome="denied",
            detail={"reasons": [str(exc)]},
        )
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    try:
        result = await execute_control_command(
            target, plan.adapter_id, request.operation,
            plan.parameters, authorization=decision,
        )
        result_payload = result.model_dump(mode="json")
        action = getattr(result, "action", None)
        audit_detail = {"result": result_payload}
        if action is not None:
            audit_detail["action"] = action.model_dump(mode="json")
        STORE.save_control_audit(
            device_id=device_id, adapter_id=plan.adapter_id,
            operation=request.operation,
            outcome="success" if result.executed else "failed",
            detail=audit_detail,
        )
        return result.model_dump(mode="json")
    except ControlExecutorNotImplemented as exc:
        STORE.save_control_audit(
            device_id=device_id, adapter_id=plan.adapter_id,
            operation=request.operation, outcome="unsupported",
            detail={"error": str(exc)},
        )
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        STORE.save_control_audit(
            device_id=device_id, adapter_id=plan.adapter_id,
            operation=request.operation, outcome="error",
            detail={"error": f"{type(exc).__name__}: {exc}"},
        )
        raise HTTPException(status_code=502, detail="Control execution failed") from exc


@app.get("/control-audit")
async def control_audit(
    limit: int = Query(default=100, ge=1, le=1000),
    authorization: str | None = Header(default=None),
) -> list[dict[str, Any]]:
    decision = authorize("admin", authorization)
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    return STORE.control_audit(limit=limit)


@app.get("/devices/{device_id}/capability-contract")
async def device_capability_contract(device_id: str) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id == device_id:
            return build_capability_contract(item).model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.post("/devices/{device_id}/probe-adapters")
async def probe_adapters(
    device_id: str, timeout: float = Query(default=3.0, ge=0.5, le=10.0)
) -> list[dict[str, object]]:
    for item in await registry.list_devices():
        if item.id == device_id:
            results = await probe_device_adapters(item, timeout=timeout)
            return [result.model_dump(mode="json") for result in results]
    raise HTTPException(status_code=404, detail="Device not found")


@app.get("/devices/{device_id}/adapters/upnp-av/state")
async def upnp_av_state(
    device_id: str, timeout: float = Query(default=3.0, ge=0.5, le=10.0)
) -> dict[str, object]:
    for item in await registry.list_devices():
        if item.id == device_id:
            provider_read = await read_state_provider(
                item, "upnp-av", timeout=timeout
            )
            await _publish_provider_read(item.id, provider_read)
            return provider_read.state.model_dump(mode="json")
    raise HTTPException(status_code=404, detail="Device not found")


@app.get("/categories")
async def categories() -> dict[str, object]:
    counts = await registry.category_counts()
    unknown = counts.get("unknown", 0)
    total = sum(counts.values())
    return {"counts": counts, "classified": total - unknown, "unknown": unknown, "total": total}


@app.get("/identity-candidates")
async def identity_candidates(
    min_confidence: float = Query(default=0.65, ge=0.5, le=1.0),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    devices = await registry.list_devices()
    candidates = find_identity_candidates(
        devices, min_confidence=min_confidence, limit=limit
    )
    return [item.model_dump(mode="json") for item in candidates]


@app.get("/observations")
async def observations(
    device_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
) -> list[dict[str, Any]]:
    return await registry.history(device_id=device_id, limit=limit)


@app.get("/storage")
async def observation_storage() -> dict[str, object]:
    return await asyncio.to_thread(storage_status, STORE, RETENTION_POLICY)


@app.get("/observation-summaries")
async def observation_summaries(
    device_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
) -> list[dict[str, object]]:
    return await asyncio.to_thread(daily_summaries, STORE, device_id=device_id, limit=limit)


@app.get("/devices/{device_id}/observations")
async def device_observations(
    device_id: str,
    limit: int = Query(default=100, ge=1, le=1000),
) -> list[dict[str, Any]]:
    return await registry.history(device_id=device_id, limit=limit)


@app.get("/events")
async def recent_events(
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict[str, Any]]:
    return await events.recent(limit)


@app.delete("/devices")
async def clear_devices(authorization: str | None = Header(default=None)) -> dict[str, str]:
    decision = authorize("admin", authorization)
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    await registry.clear()
    await live_state.clear()
    await events.publish("registry.cleared", {})
    return {"status": "cleared"}


@app.post("/discover")
async def discover(request: DiscoveryRequest) -> dict[str, object]:
    selected = request.sources or sorted(DISCOVERY_SOURCES)
    try:
        return await _discover_internal(selected, request.timeout, "manual")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.websocket("/ws/events")
async def websocket_events(websocket: WebSocket) -> None:
    await websocket.accept()
    queue = await events.subscribe()
    try:
        await websocket.send_json(
            {
                "sequence": 0,
                "type": "snapshot",
                "payload": {
                    "stats": await registry.stats(),
                    "devices": [item.model_dump(mode="json") for item in await registry.list_devices()],
                    "live_state": [item.model_dump(mode="json") for item in await live_state.list()],
                },
            }
        )
        while True:
            event = await queue.get()
            await websocket.send_json(event)
    except WebSocketDisconnect:
        pass
    finally:
        await events.unsubscribe(queue)
