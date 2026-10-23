from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import __version__
from .identity_links import find_identity_candidates
from .discovery_registry import discovery_source_catalog, discovery_source_names
from .capabilities import build_capability_contract
from .command_planners import command_planner_catalog
from .registry_integrity import registry_integrity_report
from .vendor_cloud_providers import build_vendor_cloud_inventory, vendor_cloud_provider_catalog
from .device_identity_integrity import device_identity_integrity_report
from .adapter_runtime import adapter_runtime_catalog
from .adapter_probes import probe_device_adapters as run_adapter_probes
from .kasa_runtime import KasaCredentialsNotConfigured, KasaReadFailure, current_kasa_credential_status
from .live_state import LiveStateStore
from .control_policy import current_control_policy
from .operator_control import current_operator_control_lease, current_operator_control_policy
from .state_providers import (
    StateProviderNotImplemented,
    read_state_provider,
    state_provider_catalog,
)
from .control_execution import control_executor_catalog, control_executor_enabled
from .commands import plan_device_command
from .areas import build_area_inventory
from .camera_inventory import build_camera_inventory
from .camera_access import build_camera_access_inventory
from .camera_access_verification import verify_camera_access as run_camera_access_verification
from .camera_protocol_verification import verify_camera_protocols as run_camera_protocol_verification
from .camera_credentials import current_camera_credential_status
from .onvif_media_metadata import discover_onvif_media_metadata
from .rtsp_sdp_metadata import discover_rtsp_sdp_metadata
from .camera_stream_readiness import camera_stream_readiness as run_camera_stream_readiness, current_gstreamer_backend_status
from .camera_stream_engine import current_stream_engine_status
from .camera_stream_authorization import current_stream_execution_policy
from .control_review import build_control_review_queue
from .control_review_decisions import decorate_control_review_queue
from .control_profile_proposals import build_reviewed_profile_proposals
from .control_target_contracts import build_proposal_target_contracts, validate_proposal_target
from .inactive_profile_readiness import assess_inactive_profile_readiness
from .activation_prerequisites import build_activation_prerequisite_contracts
from .promotion_proposals import build_executable_profile_promotion_proposals
from .promotion_records import render_inert_promotion_record
from .promotion_record_readiness import assess_inert_promotion_record_readiness
from .executable_profile_registration import build_executable_profile_registration_contracts
from .runtime_baseline_binding import bind_executable_profile_runtime_baselines
from .dynamic_executable_profiles import build_dynamic_executable_profile_registry_view
from .dynamic_profile_readiness import (
    DynamicExecutableProfileReadinessSet, assess_dynamic_executable_profile_readiness,
)
from .dynamic_execution_link_contract import (
    DynamicExecutionLinkContractSet, build_dynamic_execution_link_contracts,
)
from .dynamic_execution_links import build_dynamic_execution_link_ledger_view, latest_link_state
from .dynamic_link_reconciliation import (
    DynamicLinkReconciliationSet, assess_dynamic_link_reconciliation,
)
from .dynamic_execution_lifecycle import DynamicExecutionLifecycleSet, build_dynamic_execution_lifecycle
from .dynamic_physical_control_prerequisites import build_dynamic_physical_control_transition_contracts
from .dynamic_physical_control_authorization import (
    build_dynamic_physical_control_transition_ledger_view, current_transition_states,
)
from .control_catalog import build_device_control_catalog, build_fleet_control_inventory
from .control_readiness import assess_control_readiness
from .control_sessions import (
    build_safe_control_session, linked_safe_control_profile_ids, safe_control_profile,
    safe_control_profile_catalog,
)
from .auth import authorize
from .registry import DeviceRegistry

Discoverer = Callable[[list[str], float, str], Awaitable[dict[str, object]]]
ReviewDecisionLoader = Callable[[bool, int], list[dict[str, Any]]]
InactiveProfileLoader = Callable[[int], list[dict[str, Any]]]
ActivationDecisionLoader = Callable[[bool, int], list[dict[str, Any]]]
PromotionRecordLoader = Callable[[int], list[dict[str, Any]]]
DynamicExecutableProfileLoader = Callable[[int], list[dict[str, Any]]]
DynamicExecutionLinkLoader = Callable[[bool, int], list[dict[str, Any]]]
DynamicPhysicalTransitionLoader = Callable[[bool, int], list[dict[str, Any]]]


def _device_summary(device: Any) -> dict[str, Any]:
    return {
        "id": device.id,
        "name": device.display_name,
        "vendor": device.vendor,
        "model": device.model,
        "device_type": device.device_type,
        "area": device.area,
        "category": device.category,
        "category_confidence": device.category_confidence,
        "category_evidence": list(device.category_evidence),
        "ip_addresses": sorted(device.ip_addresses),
        "mac_addresses": sorted(device.mac_addresses),
        "ble_addresses": sorted(device.ble_addresses),
        "sources": sorted(item.value for item in device.sources),
        "capabilities": sorted(device.capabilities),
        "confidence": device.confidence,
        "last_seen": device.last_seen.isoformat(),
    }


def create_mcp_server(
    registry: DeviceRegistry,
    discoverer: Discoverer,
    live_state: LiveStateStore | None = None,
    review_decision_loader: ReviewDecisionLoader | None = None,
    inactive_profile_loader: InactiveProfileLoader | None = None,
    activation_decision_loader: ActivationDecisionLoader | None = None,
    promotion_record_loader: PromotionRecordLoader | None = None,
    dynamic_executable_profile_loader: DynamicExecutableProfileLoader | None = None,
    dynamic_execution_link_loader: DynamicExecutionLinkLoader | None = None,
    dynamic_physical_transition_loader: DynamicPhysicalTransitionLoader | None = None,
) -> MCPServer:
    state_store = live_state or LiveStateStore()
    decision_loader = review_decision_loader or (lambda latest_only, limit: [])
    profile_loader = inactive_profile_loader or (lambda limit: [])
    activation_loader = activation_decision_loader or (lambda latest_only, limit: [])
    promotion_record_loader_fn = promotion_record_loader or (lambda limit: [])
    dynamic_profile_loader_fn = dynamic_executable_profile_loader or (lambda limit: [])
    dynamic_link_loader_fn = dynamic_execution_link_loader or (lambda latest_only, limit: [])
    dynamic_transition_loader_fn = dynamic_physical_transition_loader or (lambda latest_only, limit: [])
    server = MCPServer(
        name="project-iot-discovery",
        title="Project iOt Discovery",
        version=__version__,
        instructions=(
            "Read and discover devices from the local Project iOt Discovery registry. "
            "This MCP surface does not expose device-control actions yet."
        ),
    )

    @server.tool(description="Return summary statistics for the persistent device registry.")
    async def registry_stats() -> dict[str, int]:
        return await registry.stats()

    @server.tool(description="Return device category counts from the persistent registry.")
    async def category_stats() -> dict[str, object]:
        counts = await registry.category_counts()
        unknown = counts.get("unknown", 0)
        total = sum(counts.values())
        return {"counts": counts, "classified": total - unknown, "unknown": unknown, "total": total}

    @server.tool(
        description=(
            "Return normalized camera inventory and discovery protocol hints. "
            "Read-only; no camera login, stream access, or control is performed."
        )
    )
    async def camera_inventory() -> dict[str, Any]:
        devices = await registry.list_devices()
        return build_camera_inventory(devices).model_dump(mode="json")

    @server.tool(
        description=(
            "Return candidate camera live-feed access mechanisms derived from "
            "existing discovery evidence and vendor profiles. Read-only; no "
            "login, active probe, stream fetch, or control is performed."
        )
    )
    async def camera_access_capabilities() -> dict[str, Any]:
        devices = await registry.list_devices()
        return build_camera_access_inventory(devices).model_dump(mode="json")

    @server.tool(
        description=(
            "Verify registry-bound local camera endpoints with TCP connect/close only. "
            "Uses only observed local IPs and advertised camera service ports. "
            "No credentials, protocol request, stream fetch, or control is performed."
        )
    )
    async def verify_camera_access(
        device_id: str,
        timeout: float = 1.5,
    ) -> dict[str, Any]:
        if timeout < 0.2 or timeout > 5.0:
            raise ValueError("timeout must be between 0.2 and 5.0 seconds")
        for device in await registry.list_devices():
            if device.id == device_id:
                result = await run_camera_access_verification(
                    device,
                    timeout=timeout,
                )
                return result.model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(
        description=(
            "Verify RTSP or ONVIF protocol identity for registry-bound local camera endpoints. "
            "RTSP uses OPTIONS only and ONVIF uses pre-auth GetSystemDateAndTime only. "
            "No credentials, media description, stream setup, stream fetch, or control is performed."
        )
    )
    async def verify_camera_protocols(
        device_id: str,
        timeout: float = 1.5,
    ) -> dict[str, Any]:
        if timeout < 0.2 or timeout > 5.0:
            raise ValueError("timeout must be between 0.2 and 5.0 seconds")
        for device in await registry.list_devices():
            if device.id == device_id:
                result = await run_camera_protocol_verification(
                    device,
                    timeout=timeout,
                )
                return result.model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(
        description=(
            "Return per-camera credential readiness and deterministic systemd credential key. "
            "Never returns username/password values and never reads credentials from environment variables."
        )
    )
    async def camera_credential_status(device_id: str) -> dict[str, Any]:
        for device in await registry.list_devices():
            if device.id == device_id:
                return current_camera_credential_status(device).model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(
        description=(
            "Retrieve authenticated read-only ONVIF media metadata for a registry-bound camera. "
            "Uses systemd-backed camera credentials with HTTP Digest authentication. "
            "Returns sanitized media profiles and stream URI metadata only; no SETUP, PLAY, frame fetch, snapshot, or control."
        )
    )
    async def camera_media_metadata(
        device_id: str,
        timeout: float = 3.0,
    ) -> dict[str, Any]:
        if timeout < 0.5 or timeout > 10.0:
            raise ValueError("timeout must be between 0.5 and 10.0 seconds")
        for device in await registry.list_devices():
            if device.id == device_id:
                result = await discover_onvif_media_metadata(
                    device,
                    timeout=timeout,
                )
                return result.model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(
        description=(
            "Retrieve authenticated read-only RTSP SDP metadata for ONVIF-discovered registry-bound streams. "
            "Uses DESCRIBE only and Digest authentication only. "
            "Never performs SETUP, PLAY, RTP/RTCP receive, frame fetch, or camera control."
        )
    )
    async def camera_sdp_metadata(
        device_id: str,
        timeout: float = 3.0,
    ) -> dict[str, Any]:
        if timeout < 0.5 or timeout > 10.0:
            raise ValueError("timeout must be between 0.5 and 10.0 seconds")
        for device in await registry.list_devices():
            if device.id == device_id:
                result = await discover_rtsp_sdp_metadata(
                    device,
                    timeout=timeout,
                )
                return result.model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(
        description=(
            "Report the local GStreamer RTSP backend and whether a safe in-memory credential path is available. "
            "Does not contact cameras and never starts playback."
        )
    )
    async def camera_stream_backend() -> dict[str, Any]:
        return current_gstreamer_backend_status().model_dump(mode="json")

    @server.tool(
        description=(
            "Report the in-process GStreamer camera stream engine capability. "
            "No camera is contacted and no playback is started."
        )
    )
    async def camera_stream_engine() -> dict[str, Any]:
        return current_stream_engine_status().model_dump(mode="json")

    @server.tool(
        description=(
            "Report the camera stream execution authorization policy. "
            "Informational only; does not issue permits or start playback."
        )
    )
    async def camera_stream_execution_policy() -> dict[str, Any]:
        return current_stream_execution_policy().model_dump(mode="json")

    @server.tool(
        description=(
            "Evaluate whether a camera's v31 RTSP/SDP metadata can be executed by the local GStreamer backend. "
            "This performs metadata discovery only; no SETUP, PLAY, RTP/RTCP receive, or media fetch is performed."
        )
    )
    async def camera_stream_readiness(
        device_id: str,
        timeout: float = 3.0,
    ) -> dict[str, Any]:
        if timeout < 0.5 or timeout > 10.0:
            raise ValueError("timeout must be between 0.5 and 10.0 seconds")
        for device in await registry.list_devices():
            if device.id == device_id:
                result = await run_camera_stream_readiness(
                    device,
                    timeout=timeout,
                )
                return result.model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(description="List registered non-mutating discovery sources.")
    async def discovery_sources() -> list[dict[str, object]]:
        return discovery_source_catalog()

    @server.tool(description="List registered non-mutating command planners.")
    async def command_planners() -> list[dict[str, object]]:
        return command_planner_catalog()

    @server.tool(description="Audit provider registries against canonical adapter definitions.")
    async def registry_integrity() -> dict[str, Any]:
        return registry_integrity_report()

    @server.tool(description="List vendor-cloud provider status without authenticating to any provider.")
    async def vendor_cloud_providers() -> dict[str, Any]:
        providers = vendor_cloud_provider_catalog()
        return {
            "providers": [item.model_dump(mode="json") for item in providers],
            "provider_count": len(providers),
            "read_only": True,
            "authentication_performed": False,
            "live_view_performed": False,
            "execution_surface_exposed": False,
            "control_supported": False,
        }

    @server.tool(description="List vendor-cloud device candidates from local registry evidence only.")
    async def vendor_cloud_inventory() -> dict[str, Any]:
        devices = await registry.list_devices()
        return build_vendor_cloud_inventory(devices).model_dump(mode="json")

    @server.tool(description="Audit current discovered-device identity evidence without mutating registry state.")
    async def device_identity_integrity() -> dict[str, Any]:
        return device_identity_integrity_report(await registry.list_devices())

    @server.tool(description="List adapter runtime readiness for probes, state readers, and control executors.")
    async def adapter_runtime() -> list[dict[str, object]]:
        return adapter_runtime_catalog()

    @server.tool(description="Return the current mutating-control policy. Writes are disabled by default.")
    async def control_policy() -> dict[str, Any]:
        return current_control_policy().model_dump(mode="json")

    @server.tool(description="List implemented control executors. Informational only; no command is executed.")
    async def control_executors() -> list[dict[str, object]]:
        return control_executor_catalog()

    @server.tool(description="List read-only state providers and their matching capabilities.")
    async def state_providers() -> list[dict[str, object]]:
        return state_provider_catalog()

    @server.tool(description="Search known devices by name, vendor, model, address, source, or capability.")
    async def search_devices(query: str = "", limit: int = 50) -> list[dict[str, Any]]:
        devices = await registry.list_devices()
        needle = query.strip().lower()
        matches: list[dict[str, Any]] = []
        for device in devices:
            summary = _device_summary(device)
            haystack = " ".join(
                str(value).lower()
                for value in [summary, device.names, device.service_ids]
            )
            if needle and needle not in haystack:
                continue
            matches.append(summary)
            if len(matches) >= max(1, min(limit, 200)):
                break
        return matches

    @server.tool(description="Return evidence-backed candidate links between device identities without merging them.")
    async def list_identity_candidates(
        min_confidence: float = 0.65, limit: int = 50,
    ) -> list[dict[str, Any]]:
        if min_confidence < 0.5 or min_confidence > 1.0:
            raise ValueError("min_confidence must be between 0.5 and 1.0")
        devices = await registry.list_devices()
        candidates = find_identity_candidates(
            devices, min_confidence=min_confidence, limit=max(1, min(limit, 200))
        )
        return [item.model_dump(mode="json") for item in candidates]

    @server.tool(description="Return the full normalized record for one device ID.")
    async def get_device(device_id: str) -> dict[str, Any]:
        for device in await registry.list_devices():
            if device.id == device_id:
                payload = device.model_dump(mode="json")
                payload["display_name"] = device.display_name
                return payload
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(description="Return the normalized capability contract and matched control adapters for one device. No control action is executed.")
    async def get_device_capability_contract(device_id: str) -> dict[str, Any]:
        for device in await registry.list_devices():
            if device.id == device_id:
                return build_capability_contract(device).model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(description="Return the fleet-wide logical-control inventory. Read-only; no control action is executed.")
    async def control_inventory() -> dict[str, Any]:
        devices = await registry.list_devices()
        return build_fleet_control_inventory(devices).model_dump(mode="json")

    @server.tool(description="List control review candidates, human-review status, and missing evidence. Read-only; does not approve profiles, arm control, or execute commands.")
    async def control_review_candidates() -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        return decorate_control_review_queue(queue, decision_loader(True, 5000))

    @server.tool(description="List recorded human control-review decisions. Read-only; decisions never register profiles or grant control authority.")
    async def control_review_decisions(latest_only: bool = True, limit: int = 100) -> dict[str, Any]:
        bounded_limit = max(1, min(int(limit), 5000))
        records = decision_loader(bool(latest_only), bounded_limit)
        return {
            "count": len(records),
            "latest_only": bool(latest_only),
            "records": records,
            "profile_creation_performed": False,
            "control_authority_granted": False,
        }

    @server.tool(description="Preview deterministic structural profile proposals derived only from current approved control-review evidence. Read-only; no profile is created, armed, or granted control authority.")
    async def control_profile_proposals() -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        proposals = build_reviewed_profile_proposals(
            queue, decision_loader(True, 5000)
        )
        return proposals.model_dump(mode="json")

    @server.tool(description="Return read-only target parameter contracts for current reviewed profile proposals. Defines types and bounds only; no target is selected, persisted, registered, or granted control authority.")
    async def control_profile_target_contracts() -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        proposals = build_reviewed_profile_proposals(
            queue, decision_loader(True, 5000)
        )
        return build_proposal_target_contracts(proposals, devices).model_dump(mode="json")

    @server.tool(description="Validate hypothetical target parameters against a current reviewed proposal contract. Validation only; no command is planned, target persisted, profile registered, authority granted, or device mutated.")
    async def validate_control_profile_target(
        proposal_id: str, parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        proposals = build_reviewed_profile_proposals(queue, decision_loader(True, 5000))
        contracts = build_proposal_target_contracts(proposals, devices)
        contract = next((item for item in contracts.contracts if item.proposal_id == proposal_id), None)
        if contract is None:
            raise ValueError(f"Current reviewed profile proposal target contract not found: {proposal_id}")
        return validate_proposal_target(contract, parameters or {}).model_dump(mode="json")

    @server.tool(description="List persistently registered reviewed profiles. Read-only; all returned profiles are inactive and cannot be armed or granted control authority through MCP.")
    async def inactive_control_profiles(limit: int = 1000) -> dict[str, Any]:
        bounded = max(1, min(int(limit), 5000))
        profiles = []
        for item in profile_loader(bounded):
            rendered = dict(item)
            rendered.update({
                "active": False, "armed": False,
                "activation_supported": False, "control_authority_granted": False,
            })
            profiles.append(rendered)
        return {
            "count": len(profiles), "profiles": profiles, "all_inactive": True,
            "activation_supported": False, "control_authority_granted": False,
        }

    @server.tool(description="Assess whether stored inactive reviewed profiles still match current review evidence, structure, and target contracts. Read-only; activation remains unsupported.")
    async def inactive_control_profile_readiness() -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        proposals = build_reviewed_profile_proposals(queue, decision_loader(True, 5000))
        contracts = build_proposal_target_contracts(proposals, devices)
        return assess_inactive_profile_readiness(profile_loader(5000), proposals, contracts).model_dump(mode="json")

    @server.tool(description="Return read-only prerequisite contracts describing what would have to be true before an inactive reviewed profile could ever approach activation. No activation, arming, grant, or mutation path is exposed.")
    async def inactive_control_profile_activation_prerequisites() -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        proposals = build_reviewed_profile_proposals(queue, decision_loader(True, 5000))
        contracts = build_proposal_target_contracts(proposals, devices)
        records = profile_loader(5000)
        readiness = assess_inactive_profile_readiness(records, proposals, contracts)
        activation_decisions = activation_loader(True, 5000)
        return build_activation_prerequisite_contracts(
            records, readiness, activation_decisions
        ).model_dump(mode="json")

    @server.tool(description="Return deterministic read-only executable-profile promotion previews for current inactive profiles with current explicit activation approval. No executable profile is registered and no promotion, activation, grant, or device mutation is performed.")
    async def inactive_control_profile_promotion_proposals() -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        proposals = build_reviewed_profile_proposals(queue, decision_loader(True, 5000))
        contracts = build_proposal_target_contracts(proposals, devices)
        records = profile_loader(5000)
        readiness = assess_inactive_profile_readiness(records, proposals, contracts)
        return build_executable_profile_promotion_proposals(
            records, readiness, activation_loader(True, 5000)
        ).model_dump(mode="json")

    @server.tool(description="List immutable inert promotion records derived from current approved promotion proposals. Read-only; records are not executable profiles and cannot be armed, activated, granted, or executed through MCP.")
    async def inactive_control_profile_promotion_records(limit: int = 1000) -> dict[str, Any]:
        bounded = max(1, min(int(limit), 5000))
        records = [render_inert_promotion_record(item) for item in promotion_record_loader_fn(bounded)]
        return {
            "count": len(records), "records": records, "append_only": True,
            "executable_registry_linked": False, "promotion_supported": False,
            "promotion_performed": False, "activation_supported": False,
            "control_authority_granted": False,
        }
    @server.tool(description="Assess whether inert promotion records still exactly match a current explicitly approved promotion proposal. Read-only; no executable registry linkage, activation, arming, grant, or device mutation is performed.")
    async def inactive_control_profile_promotion_record_readiness() -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        proposals = build_reviewed_profile_proposals(queue, decision_loader(True, 5000))
        contracts = build_proposal_target_contracts(proposals, devices)
        inactive_records = profile_loader(5000)
        readiness = assess_inactive_profile_readiness(inactive_records, proposals, contracts)
        promotion_proposals = build_executable_profile_promotion_proposals(
            inactive_records, readiness, activation_loader(True, 5000)
        )
        return assess_inert_promotion_record_readiness(
            promotion_record_loader_fn(5000), promotion_proposals
        ).model_dump(mode="json")
    @server.tool(description="Return read-only executable-profile registration contracts derived from current inert promotion records. Contracts identify the remaining operator-authorization, runtime-baseline, and dynamic-registry blockers; no profile is registered or made armable.")
    async def inactive_control_profile_executable_registration_contracts() -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        proposals = build_reviewed_profile_proposals(queue, decision_loader(True, 5000))
        contracts = build_proposal_target_contracts(proposals, devices)
        inactive_records = profile_loader(5000)
        readiness = assess_inactive_profile_readiness(inactive_records, proposals, contracts)
        promotion_proposals = build_executable_profile_promotion_proposals(
            inactive_records, readiness, activation_loader(True, 5000)
        )
        promotion_records = promotion_record_loader_fn(5000)
        record_readiness = assess_inert_promotion_record_readiness(
            promotion_records, promotion_proposals
        )
        preliminary = build_executable_profile_registration_contracts(
            promotion_records, record_readiness,
            explicit_operator_authorization_supported=True,
            dynamic_registry_available=True,
        )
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
        return build_executable_profile_registration_contracts(
            promotion_records, record_readiness, baseline_status=status,
            explicit_operator_authorization_supported=True,
            dynamic_registry_available=True,
        ).model_dump(mode="json")

    @server.tool(description="Bind executable-profile candidate required-state keys to fresh normalized live-state values transiently. Read-only; values are not persisted and no command, registry mutation, activation, grant, or device mutation occurs.")
    async def inactive_control_profile_runtime_baseline_bindings() -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        proposals = build_reviewed_profile_proposals(queue, decision_loader(True, 5000))
        target_contracts = build_proposal_target_contracts(proposals, devices)
        inactive_records = profile_loader(5000)
        readiness = assess_inactive_profile_readiness(inactive_records, proposals, target_contracts)
        promotion_proposals = build_executable_profile_promotion_proposals(
            inactive_records, readiness, activation_loader(True, 5000)
        )
        promotion_records = promotion_record_loader_fn(5000)
        record_readiness = assess_inert_promotion_record_readiness(
            promotion_records, promotion_proposals
        )
        registration_contracts = build_executable_profile_registration_contracts(
            promotion_records, record_readiness,
            explicit_operator_authorization_supported=True,
            dynamic_registry_available=True,
        )
        return bind_executable_profile_runtime_baselines(
            registration_contracts, snapshots
        ).model_dump(mode="json")

    @server.tool(description="List audited dynamic executable-profile objects. Read-only; profiles are not linked into the safe-control execution lookup, cannot be armed through MCP, and grant no control authority.")
    async def dynamic_executable_profiles(limit: int = 1000) -> dict[str, Any]:
        bounded = max(1, min(int(limit), 5000))
        return build_dynamic_executable_profile_registry_view(
            dynamic_profile_loader_fn(bounded)
        ).model_dump(mode="json")

    @server.tool(description="Assess whether audited dynamic executable profiles still exactly match current approved evidence, candidate structure, and fresh registered baseline state. Read-only; execution lookup remains unlinked and no control authority is granted.")
    async def dynamic_executable_profile_readiness() -> dict[str, Any]:
        devices = await registry.list_devices()
        snapshots = {item.device_id: item for item in await state_store.list()}
        queue = build_control_review_queue(devices, snapshots)
        proposals = build_reviewed_profile_proposals(queue, decision_loader(True, 5000))
        target_contracts = build_proposal_target_contracts(proposals, devices)
        inactive_records = profile_loader(5000)
        inactive_readiness = assess_inactive_profile_readiness(inactive_records, proposals, target_contracts)
        promotion_proposals = build_executable_profile_promotion_proposals(
            inactive_records, inactive_readiness, activation_loader(True, 5000)
        )
        promotion_records = promotion_record_loader_fn(5000)
        record_readiness = assess_inert_promotion_record_readiness(
            promotion_records, promotion_proposals
        )
        preliminary = build_executable_profile_registration_contracts(
            promotion_records, record_readiness,
            explicit_operator_authorization_supported=True,
            dynamic_registry_available=True,
        )
        bindings = bind_executable_profile_runtime_baselines(preliminary, snapshots)
        status = {
            item.promotion_record_id: (
                item.binding_ready,
                "Fresh normalized runtime baseline is bound transiently."
                if item.binding_ready else " ".join(item.blockers) or "Runtime baseline binding is not ready.",
            ) for item in bindings.bindings
        }
        contracts = build_executable_profile_registration_contracts(
            promotion_records, record_readiness, baseline_status=status,
            explicit_operator_authorization_supported=True,
            dynamic_registry_available=True,
        )
        return assess_dynamic_executable_profile_readiness(
            dynamic_profile_loader_fn(5000), contracts, bindings
        ).model_dump(mode="json")

    @server.tool(description="Return read-only prerequisites for any future linkage of a current dynamic executable profile into the safe-control execution lookup. No linkage, activation, grant, broker, lease, or device mutation is performed.")
    async def dynamic_executable_profile_execution_link_prerequisites() -> dict[str, Any]:
        readiness = DynamicExecutableProfileReadinessSet.model_validate(
            await dynamic_executable_profile_readiness()
        )
        policy = current_control_policy()
        broker = current_operator_control_policy()
        lease = current_operator_control_lease()
        control_auth = authorize("control", None)
        scopes_empty = not (policy.allowed_devices or policy.allowed_adapters or policy.allowed_operations)
        adapters = {item.adapter_id for item in readiness.profiles}
        return build_dynamic_execution_link_contracts(
            readiness, physical_control_enabled=policy.enabled,
            control_scopes_empty=scopes_empty, operator_broker_enabled=broker.enabled,
            operator_lease_active=lease.active,
            explicit_operator_authorization_supported=True,
            audited_lookup_link_available=True, audited_unlink_available=True,
            control_credential_configured=control_auth.configured,
            provider_executor_enabled_by_adapter={
                adapter_id: control_executor_enabled(adapter_id) for adapter_id in adapters
            },
            linked_profile_ids=linked_safe_control_profile_ids(),
        ).model_dump(mode="json")

    @server.tool(description="Assess runtime-vs-ledger consistency and safety for dynamic execution links. Read-only; the MCP tool cannot create, revoke, grant, or execute control.")
    async def dynamic_executable_profile_execution_link_reconciliation() -> dict[str, Any]:
        readiness = DynamicExecutableProfileReadinessSet.model_validate(
            await dynamic_executable_profile_readiness()
        )
        policy = current_control_policy()
        broker = current_operator_control_policy()
        lease = current_operator_control_lease()
        control_auth = authorize("control", None)
        scopes_empty = not (policy.allowed_devices or policy.allowed_adapters or policy.allowed_operations)
        latest = latest_link_state(dynamic_link_loader_fn(True, 5000))
        ledger_linked = {
            profile_id for profile_id, event in latest.items()
            if event.action == "linked"
        }
        adapters = {item.adapter_id for item in readiness.profiles}
        return assess_dynamic_link_reconciliation(
            readiness,
            runtime_linked_profile_ids=linked_safe_control_profile_ids(),
            ledger_linked_profile_ids=ledger_linked,
            physical_control_enabled=policy.enabled,
            control_scopes_empty=scopes_empty,
            operator_broker_enabled=broker.enabled,
            operator_lease_active=lease.active,
            control_credential_configured=control_auth.configured,
            provider_executor_enabled_by_adapter={
                adapter_id: control_executor_enabled(adapter_id) for adapter_id in adapters
            },
        ).model_dump(mode="json")

    @server.tool(description="Return consolidated read-only lifecycle status for dynamic executable profiles: registration, readiness, link eligibility, quarantine/reconciliation state, and remaining authority blockers. No mutation or control authority is granted.")
    async def dynamic_executable_profile_execution_lifecycle() -> dict[str, Any]:
        readiness = DynamicExecutableProfileReadinessSet.model_validate(
            await dynamic_executable_profile_readiness()
        )
        contracts = DynamicExecutionLinkContractSet.model_validate(
            await dynamic_executable_profile_execution_link_prerequisites()
        )
        reconciliation = DynamicLinkReconciliationSet.model_validate(
            await dynamic_executable_profile_execution_link_reconciliation()
        )
        return build_dynamic_execution_lifecycle(
            dynamic_profile_loader_fn(5000), readiness, contracts, reconciliation
        ).model_dump(mode="json")

    @server.tool(description="Return read-only prerequisites for any future physical-control transition of a quarantined linked dynamic profile. This tool cannot authorize, arm, activate, grant, enable, or execute control.")
    async def dynamic_executable_profile_physical_control_prerequisites() -> dict[str, Any]:
        lifecycle = DynamicExecutionLifecycleSet.model_validate(
            await dynamic_executable_profile_execution_lifecycle()
        )
        policy = current_control_policy()
        broker = current_operator_control_policy()
        lease = current_operator_control_lease()
        control_auth = authorize("control", None)
        scopes_empty = not (policy.allowed_devices or policy.allowed_adapters or policy.allowed_operations)
        adapters = {item.adapter_id for item in lifecycle.profiles}
        current_links = latest_link_state(dynamic_link_loader_fn(True, 5000))
        states = current_transition_states(
            dynamic_transition_loader_fn(True, 5000), current_links
        )
        return build_dynamic_physical_control_transition_contracts(
            lifecycle,
            physical_control_enabled=policy.enabled,
            control_scopes_empty=scopes_empty,
            operator_broker_enabled=broker.enabled,
            operator_lease_active=lease.active,
            control_credential_configured=control_auth.configured,
            provider_executor_enabled_by_adapter={
                adapter_id: control_executor_enabled(adapter_id) for adapter_id in adapters
            },
            explicit_transition_authorization_supported=True,
            audited_quarantine_release_available=True,
            audited_activation_state_available=False,
            transition_authorized_by_profile={
                profile_id: state.transition_authorized for profile_id, state in states.items()
            },
            quarantine_release_by_profile={
                profile_id: state.quarantine_release_recorded for profile_id, state in states.items()
            },
        ).model_dump(mode="json")

    @server.tool(description="List append-only dynamic physical-transition authorization and quarantine-release metadata. Read-only; runtime quarantine stays enforced and MCP cannot mutate the ledger.")
    async def dynamic_executable_profile_physical_control_transition_events(
        latest_only: bool = True, limit: int = 1000,
    ) -> dict[str, Any]:
        bounded = max(1, min(int(limit), 5000))
        return build_dynamic_physical_control_transition_ledger_view(
            dynamic_transition_loader_fn(bool(latest_only), bounded)
        ).model_dump(mode="json")

    @server.tool(description="Return current link-bound physical-transition metadata state. Read-only; stale link bindings fail closed and grant no authority.")
    async def dynamic_executable_profile_physical_control_transition_state() -> dict[str, Any]:
        current_links = latest_link_state(dynamic_link_loader_fn(True, 5000))
        states = current_transition_states(
            dynamic_transition_loader_fn(True, 5000), current_links
        )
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

    @server.tool(description="List the append-only audited dynamic execution-link ledger. Read-only; MCP cannot link or unlink profiles and cannot grant or execute control.")
    async def dynamic_executable_profile_execution_links(
        latest_only: bool = True, limit: int = 1000,
    ) -> dict[str, Any]:
        bounded = max(1, min(int(limit), 5000))
        return build_dynamic_execution_link_ledger_view(
            dynamic_link_loader_fn(bool(latest_only), bounded)
        ).model_dump(mode="json")

    @server.tool(description="List append-only human activation-approval decisions for inactive reviewed profiles. Read-only; decisions do not promote or activate profiles and grant no control authority.")
    async def inactive_control_profile_activation_decisions(
        latest_only: bool = True, limit: int = 1000,
    ) -> dict[str, Any]:
        bounded = max(1, min(int(limit), 5000))
        records = activation_loader(bool(latest_only), bounded)
        return {
            "count": len(records), "decisions": records, "append_only": True,
            "activation_performed": False, "promotion_performed": False,
            "control_authority_granted": False,
        }

    @server.tool(description="Return user-assigned device areas and counts. Read-only; no device or registry mutation is performed.")
    async def areas() -> dict[str, Any]:
        devices = await registry.list_devices()
        return build_area_inventory(devices).model_dump(mode="json")

    @server.tool(description="Return planner-backed control capabilities for one device. Read-only; generic physical execution is never exposed.")
    async def get_device_control_catalog(device_id: str) -> dict[str, Any]:
        for device in await registry.list_devices():
            if device.id == device_id:
                return build_device_control_catalog(device).model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(description="Plan a mutating device command without executing it. Returns adapter, protocol action, policy status, and blockers.")
    async def plan_command(device_id: str, operation: str, parameters: dict[str, Any] | None = None) -> dict[str, Any]:
        for device in await registry.list_devices():
            if device.id == device_id:
                return plan_device_command(device, operation, parameters or {}).model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(description="List registered safe-control session profiles. Read-only; no control gate is opened.")
    async def control_session_profiles() -> list[dict[str, object]]:
        return safe_control_profile_catalog()

    @server.tool(description="Plan one registered safe-control session from fresh normalized state. Read-only; no grant is minted and no command is executed.")
    async def plan_control_session(profile_id: str) -> dict[str, Any]:
        try:
            profile = safe_control_profile(profile_id)
        except KeyError as exc:
            raise ValueError(str(exc)) from exc
        for device in await registry.list_devices():
            if device.id != profile.device_id:
                continue
            live = await state_store.get(device.id)
            readiness = assess_control_readiness(
                device, profile.operation, profile.target_parameters, live,
                expected_ip=profile.expected_ip, expected_mac=profile.expected_mac,
            )
            try:
                session = build_safe_control_session(profile, device, readiness, live)
                return {"profile": profile.model_dump(mode="json"), "readiness": readiness.model_dump(mode="json"), "session_plannable": True, "session": session.model_dump(mode="json"), "errors": []}
            except ValueError as exc:
                return {"profile": profile.model_dump(mode="json"), "readiness": readiness.model_dump(mode="json"), "session_plannable": False, "session": None, "errors": [str(exc)]}
        raise ValueError(f"Profile device is not present: {profile.device_id}")

    @server.tool(description="Assess control readiness for one normalized command without minting a grant or executing it.")
    async def control_readiness(
        device_id: str, operation: str, parameters: dict[str, Any] | None = None,
        expected_ip: str | None = None, expected_mac: str | None = None
    ) -> dict[str, Any]:
        for device in await registry.list_devices():
            if device.id == device_id:
                result = assess_control_readiness(
                    device, operation, parameters or {}, await state_store.get(device_id),
                    expected_ip=expected_ip, expected_mac=expected_mac,
                )
                return result.model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(description="Probe matched device adapters using read-only network requests. No device-control command is sent.")
    async def probe_device_adapters(device_id: str, timeout: float = 3.0) -> list[dict[str, Any]]:
        if timeout < 0.5 or timeout > 10:
            raise ValueError("timeout must be between 0.5 and 10 seconds")
        for device in await registry.list_devices():
            if device.id == device_id:
                results = await run_adapter_probes(device, timeout=timeout)
                return [item.model_dump(mode="json") for item in results]
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(description="Read current state through a registered read-only provider and update the normalized live-state cache.")
    async def get_provider_state(
        device_id: str, provider_id: str, timeout: float = 3.0
    ) -> dict[str, Any]:
        if timeout < 0.5 or timeout > 10:
            raise ValueError("timeout must be between 0.5 and 10 seconds")
        for device in await registry.list_devices():
            if device.id != device_id:
                continue
            try:
                provider_read = await read_state_provider(
                    device, provider_id, timeout=timeout
                )
            except StateProviderNotImplemented as exc:
                raise ValueError(str(exc)) from exc
            except KasaCredentialsNotConfigured:
                return {
                    "provider_id": provider_id,
                    "available": False,
                    "reason": "credentials_not_configured",
                }
            except KasaReadFailure as exc:
                return {"provider_id": provider_id, **exc.as_dict()}
            snapshot = await state_store.update(
                device.id, provider_read.provider_id,
                provider_read.normalized_values, stale_after_seconds=300.0,
            )
            return {
                "provider_id": provider_read.provider_id,
                "state": provider_read.state.model_dump(mode="json"),
                "normalized_values": provider_read.normalized_values,
                "live_state": snapshot.model_dump(mode="json"),
            }
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(description="Read current UPnP AV volume, mute, and transport state using only allowlisted non-mutating SOAP actions.")
    async def get_upnp_av_state(device_id: str, timeout: float = 3.0) -> dict[str, Any]:
        if timeout < 0.5 or timeout > 10:
            raise ValueError("timeout must be between 0.5 and 10 seconds")
        for device in await registry.list_devices():
            if device.id == device_id:
                provider_read = await read_state_provider(
                    device, "upnp-av", timeout=timeout
                )
                await state_store.update(
                    device.id, provider_read.provider_id,
                    provider_read.normalized_values, stale_after_seconds=300.0,
                )
                return provider_read.state.model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(description="Return whether Kasa credentials are configured without exposing credential values.")
    async def kasa_credential_status() -> dict[str, Any]:
        return current_kasa_credential_status().model_dump(mode="json")

    @server.tool(description="Read current Kasa power/brightness state. Requires configured Kasa credentials and performs no mutation.")
    async def get_kasa_state(device_id: str, timeout: float = 3.0) -> dict[str, Any]:
        if timeout < 0.5 or timeout > 10:
            raise ValueError("timeout must be between 0.5 and 10 seconds")
        for device in await registry.list_devices():
            if device.id != device_id:
                continue
            try:
                provider_read = await read_state_provider(
                    device, "kasa-local", timeout=timeout
                )
            except KasaCredentialsNotConfigured:
                return {"available": False, "reason": "credentials_not_configured"}
            except KasaReadFailure as exc:
                return exc.as_dict()
            await state_store.update(
                device.id, provider_read.provider_id,
                provider_read.normalized_values, stale_after_seconds=300.0,
            )
            return provider_read.state.model_dump(mode="json")
        raise ValueError(f"Unknown device_id: {device_id}")

    @server.tool(description="Return cached vendor-neutral live state for one device, including field freshness and source.")
    async def get_live_state(device_id: str) -> dict[str, Any]:
        devices = {item.id for item in await registry.list_devices()}
        if device_id not in devices:
            raise ValueError(f"Unknown device_id: {device_id}")
        return (await state_store.get(device_id)).model_dump(mode="json")

    @server.tool(description="List cached vendor-neutral live state across devices. No network read or mutation is performed.")
    async def list_live_state(fresh_only: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        snapshots = await state_store.list(fresh_only=fresh_only)
        cap = max(1, min(limit, 200))
        return [item.model_dump(mode="json") for item in snapshots[:cap]]

    @server.tool(description="Return recent discovery evidence for a device.")
    async def get_device_observations(device_id: str, limit: int = 20) -> list[dict[str, Any]]:
        devices = {item.id for item in await registry.list_devices()}
        if device_id not in devices:
            raise ValueError(f"Unknown device_id: {device_id}")
        return await registry.history(device_id=device_id, limit=max(1, min(limit, 100)))

    @server.tool(description="Run a local discovery scan. This discovers devices but does not control them.")
    async def scan_devices(
        sources: list[str] | None = None,
        timeout: float = 3.0,
    ) -> dict[str, Any]:
        selected = sources or list(discovery_source_names())
        if timeout < 0.5 or timeout > 15:
            raise ValueError("timeout must be between 0.5 and 15 seconds")
        result = await discoverer(selected, timeout, "mcp")
        return {
            "observations": result.get("observations", 0),
            "persisted_observations": result.get("persisted_observations", 0),
            "ephemeral_ble": result.get("ephemeral_ble", 0),
            "device_count": result.get("device_count", 0),
            "new_devices": result.get("new_devices", 0),
            "by_source": result.get("by_source", {}),
            "errors": result.get("errors", {}),
        }

    return server
