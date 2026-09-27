from __future__ import annotations

from typing import Any
from ipaddress import ip_address
import re

from pydantic import BaseModel, Field

from .control_catalog import DeviceControlCapability, build_device_control_catalog
from .control_sessions import state_command
from .live_state import DeviceLiveState
from .models import DeviceRecord


class ControlReviewCandidate(BaseModel):
    device_id: str
    device_name: str
    operation: str
    label: str
    domain: str
    adapter_id: str
    protocol: str
    required_capabilities: list[str] = Field(default_factory=list)
    expected_ip: str | None = None
    expected_mac: str | None = None
    expected_model: str | None = None
    state_key: str | None = None
    state_source: str | None = None
    current_value: Any = None
    state_fresh: bool = False
    recovery_commands: list[dict[str, Any]] = Field(default_factory=list)
    companion_state: dict[str, Any] = Field(default_factory=dict)
    executor_implemented: bool = False
    executor_enabled: bool = False
    ready_for_review: bool = False
    blockers: list[str] = Field(default_factory=list)
    automatic_profile_creation_allowed: bool = False


class ControlReviewQueue(BaseModel):
    candidate_count: int = 0
    ready_for_review_count: int = 0
    ready_device_count: int = 0
    blocked_count: int = 0
    device_count: int = 0
    candidates: list[ControlReviewCandidate] = Field(default_factory=list)
    automatic_profile_creation_allowed: bool = False


def _identity_pin(
    values: set[str], label: str, blockers: list[str], *, ipv4: bool = False
) -> str | None:
    candidates = []
    for value in values:
        if ipv4:
            try:
                address = ip_address(value)
            except ValueError:
                blockers.append(f"Invalid {label} is present.")
                continue
            if address.version != 4:
                continue
            if address.is_unspecified or address.is_multicast or address.is_loopback:
                blockers.append(f"Unusable {label} is present.")
                continue
            candidates.append(str(address))
        elif re.fullmatch(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}", value):
            candidates.append(value.lower())
        else:
            blockers.append(f"Invalid {label} is present.")
    candidates = sorted(set(candidates))
    if not candidates:
        blockers.append(f"No stable {label} is available for identity pinning.")
        return None
    if len(candidates) > 1:
        blockers.append(f"Multiple {label} values are present; identity pinning is ambiguous.")
        return None
    return candidates[0]


def _candidate(
    device: DeviceRecord,
    live: DeviceLiveState,
    item: DeviceControlCapability,
) -> ControlReviewCandidate:
    blockers: list[str] = []
    expected_ip = _identity_pin(device.ip_addresses, "IPv4 address", blockers, ipv4=True)
    expected_mac = _identity_pin(device.mac_addresses, "MAC address", blockers)
    expected_model = str(device.model or "").strip() or None
    if expected_model is None:
        blockers.append("No model fingerprint is available for identity pinning.")

    state_key = item.state_key
    state_source: str | None = None
    current_value: Any = None
    state_fresh = False
    recovery_commands: list[dict[str, Any]] = []
    companion_state: dict[str, Any] = {}
    if not state_key:
        blockers.append("No normalized state key is registered for reversible review.")
    else:
        field = live.fields.get(state_key)
        if field is None:
            blockers.append(f"No normalized baseline state is available for {state_key}.")
        else:
            state_source = field.source
            current_value = field.value
            state_fresh = field.fresh
            if not field.fresh:
                blockers.append(f"Normalized baseline state is stale for {state_key}.")
            if field.source != item.adapter_id:
                blockers.append(
                    f"Baseline state source mismatch: expected {item.adapter_id}, got {field.source}."
                )
            try:
                recovery = state_command(state_key, field.value)
            except ValueError:
                blockers.append(f"No deterministic recovery mapping exists for {state_key}.")
            else:
                if recovery.operation != item.operation:
                    blockers.append(
                        f"Recovery mapping uses {recovery.operation}, not {item.operation}."
                    )
                else:
                    recovery_commands.append(recovery.model_dump(mode="json"))

    companion_keys = ("power.on",) if item.operation == "light.set_brightness" else ()
    for companion_key in companion_keys:
        field = live.fields.get(companion_key)
        if field is None:
            blockers.append(f"Companion recovery state is missing for {companion_key}.")
            continue
        companion_state[companion_key] = field.value
        if not field.fresh:
            blockers.append(f"Companion recovery state is stale for {companion_key}.")
        if field.source != item.adapter_id:
            blockers.append(
                f"Companion state source mismatch for {companion_key}: "
                f"expected {item.adapter_id}, got {field.source}."
            )
        try:
            companion = state_command(companion_key, field.value)
        except ValueError:
            blockers.append(f"No deterministic companion recovery mapping exists for {companion_key}.")
        else:
            rendered = companion.model_dump(mode="json")
            if rendered not in recovery_commands:
                recovery_commands.append(rendered)

    if not item.executor_implemented:
        blockers.append(f"No control executor is implemented for {item.adapter_id}.")
    return ControlReviewCandidate(
        device_id=device.id,
        device_name=device.display_name,
        operation=item.operation,
        label=item.label,
        domain=item.domain,
        adapter_id=item.adapter_id,
        protocol=item.protocol,
        required_capabilities=list(item.required_capabilities),
        expected_ip=expected_ip,
        expected_mac=expected_mac,
        expected_model=expected_model,
        state_key=state_key,
        state_source=state_source,
        current_value=current_value,
        state_fresh=state_fresh,
        recovery_commands=recovery_commands,
        companion_state=companion_state,
        executor_implemented=item.executor_implemented,
        executor_enabled=item.executor_enabled,
        ready_for_review=not blockers,
        blockers=blockers,
        automatic_profile_creation_allowed=False,
    )


def build_control_review_queue(
    devices: list[DeviceRecord],
    live_by_device: dict[str, DeviceLiveState],
) -> ControlReviewQueue:
    candidates: list[ControlReviewCandidate] = []
    for device in devices:
        live = live_by_device.get(device.id, DeviceLiveState(device_id=device.id))
        catalog = build_device_control_catalog(device)
        for item in catalog.operations:
            if item.reviewed_for_physical_execution:
                continue
            candidates.append(_candidate(device, live, item))
    candidates.sort(
        key=lambda item: (
            not item.ready_for_review,
            item.device_name.lower(),
            item.domain,
            item.operation,
        )
    )
    ready = sum(item.ready_for_review for item in candidates)
    return ControlReviewQueue(
        candidate_count=len(candidates),
        ready_for_review_count=ready,
        ready_device_count=len({item.device_id for item in candidates if item.ready_for_review}),
        blocked_count=len(candidates) - ready,
        device_count=len({item.device_id for item in candidates}),
        candidates=candidates,
        automatic_profile_creation_allowed=False,
    )
