from __future__ import annotations

from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Mapping

from pydantic import BaseModel, Field

from .commands import plan_device_command
from .control_readiness import ControlReadiness
from .live_state import DeviceLiveState
from .models import DeviceRecord


class SafeControlProfile(BaseModel):
    profile_id: str
    display_name: str
    device_id: str
    adapter_id: str
    operation: str
    state_provider_id: str | None = None
    target_parameters: dict[str, Any] = Field(default_factory=dict)
    expected_ip: str | None = None
    expected_mac: str | None = None
    expected_model: str | None = None
    required_capabilities: set[str] = Field(default_factory=set)
    required_state: dict[str, Any] = Field(default_factory=dict)


class SafeControlCommand(BaseModel):
    operation: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class SafeControlSession(BaseModel):
    session_id: str
    profile_id: str
    created_at: str
    device_id: str
    device_name: str
    adapter_id: str
    operation: str
    state_provider_id: str
    target_parameters: dict[str, Any] = Field(default_factory=dict)
    baseline_parameters: dict[str, Any] = Field(default_factory=dict)
    state_key: str
    baseline_value: Any
    target_value: Any
    baseline_state: dict[str, Any] = Field(default_factory=dict)
    recovery_commands: list[SafeControlCommand] = Field(default_factory=list)
    allowed_operations: set[str] = Field(default_factory=set)
    expected_ip: str | None = None
    expected_mac: str | None = None
    expected_model: str | None = None


_PROFILES: Mapping[str, SafeControlProfile] = MappingProxyType({
    "office-power-roundtrip": SafeControlProfile(
        profile_id="office-power-roundtrip",
        display_name="Office HS200 power round trip",
        device_id="0fc588a5-2fa1-4525-be67-d87fee017530",
        adapter_id="kasa-local",
        operation="power.set",
        state_provider_id="kasa-local",
        target_parameters={"on": False},
        expected_ip="192.168.99.107",
        expected_mac="48:22:54:2e:65:95",
        expected_model="HS200",
        required_capabilities={"kasa.local", "power.switch"},
        required_state={"power.on": True},
    ),

    "laundry-brightness-roundtrip": SafeControlProfile(
        profile_id="laundry-brightness-roundtrip",
        display_name="Laundry Room KS230 brightness round trip",
        device_id="2c568630-b1a6-4efb-9b57-15aa91ee4065",
        adapter_id="kasa-local",
        operation="light.set_brightness",
        state_provider_id="kasa-local",
        target_parameters={"brightness": 50},
        expected_ip="192.168.99.6",
        expected_mac="9c:a2:f4:b7:30:be",
        expected_model="KS230",
        required_capabilities={"kasa.local", "kasa.dimmer"},
        required_state={"power.on": False},
    ),
})


_LINKED_PROFILES: dict[str, SafeControlProfile] = {}


def link_safe_control_profile(profile: SafeControlProfile) -> None:
    if profile.profile_id in _PROFILES:
        raise ValueError(f"Dynamic profile ID collides with a static safe-control profile: {profile.profile_id}")
    if profile.profile_id in _LINKED_PROFILES:
        raise ValueError(f"Safe-control profile is already linked: {profile.profile_id}")
    _LINKED_PROFILES[profile.profile_id] = profile.model_copy(deep=True)


def unlink_safe_control_profile(profile_id: str) -> bool:
    return _LINKED_PROFILES.pop(profile_id, None) is not None


def clear_linked_safe_control_profiles() -> None:
    _LINKED_PROFILES.clear()


def linked_safe_control_profile_ids() -> set[str]:
    return set(_LINKED_PROFILES)


def safe_control_profile(profile_id: str) -> SafeControlProfile:
    profile = _PROFILES.get(profile_id) or _LINKED_PROFILES.get(profile_id)
    if profile is None:
        raise KeyError(f"Unknown safe-control profile: {profile_id}")
    return profile.model_copy(deep=True)


def safe_control_profile_catalog() -> list[dict[str, object]]:
    profiles = list(_PROFILES.values()) + list(_LINKED_PROFILES.values())
    return [profile.model_dump(mode="json") for profile in profiles]


def state_parameters(operation: str, value: Any) -> dict[str, Any]:
    if operation == "power.set" and isinstance(value, bool):
        return {"on": value}
    if operation == "light.set_brightness" and type(value) is int and 0 <= value <= 100:
        return {"brightness": value}
    if operation == "media.set_volume" and type(value) is int and 0 <= value <= 100:
        return {"volume": value}
    raise ValueError(
        f"Cannot construct recovery parameters for {operation} from state value {value!r}"
    )


def state_command(state_key: str, value: Any) -> SafeControlCommand:
    if state_key == "power.on" and isinstance(value, bool):
        return SafeControlCommand(operation="power.set", parameters={"on": value})
    if state_key == "light.brightness" and type(value) is int and 0 <= value <= 100:
        return SafeControlCommand(operation="light.set_brightness", parameters={"brightness": value})
    if state_key == "media.volume" and type(value) is int and 0 <= value <= 100:
        return SafeControlCommand(operation="media.set_volume", parameters={"volume": value})
    raise ValueError(f"Cannot construct a recovery command for state {state_key}={value!r}")


def validate_profile_identity(profile: SafeControlProfile, device: DeviceRecord) -> None:
    if device.id != profile.device_id:
        raise ValueError("Safe-control profile is bound to a different device ID.")
    if profile.expected_ip and profile.expected_ip not in device.ip_addresses:
        raise ValueError(f"Expected profile IP is not present: {profile.expected_ip}")
    macs = {value.lower() for value in device.mac_addresses}
    if profile.expected_mac and profile.expected_mac.lower() not in macs:
        raise ValueError(f"Expected profile MAC is not present: {profile.expected_mac}")
    if profile.expected_model and device.model != profile.expected_model:
        raise ValueError(f"Expected profile model is not present: {profile.expected_model}")
    missing = profile.required_capabilities.difference(device.capabilities)
    if missing:
        raise ValueError("Safe-control profile capabilities are missing: " + ", ".join(sorted(missing)))


def build_safe_control_session(
    profile: SafeControlProfile,
    device: DeviceRecord,
    readiness: ControlReadiness,
    live: DeviceLiveState,
) -> SafeControlSession:
    validate_profile_identity(profile, device)
    plan = plan_device_command(device, profile.operation, profile.target_parameters)
    if plan.adapter_id != profile.adapter_id:
        raise ValueError(
            f"Profile adapter mismatch: expected {profile.adapter_id}, got {plan.adapter_id}"
        )
    if readiness.device_id != profile.device_id:
        raise ValueError("Readiness result is bound to a different device.")
    if readiness.operation != profile.operation or readiness.parameters != plan.parameters:
        raise ValueError("Readiness result does not match the profile command intent.")
    if readiness.expected_ip_matches is False or readiness.expected_mac_matches is False:
        raise ValueError("Readiness identity binding does not match the safe-control profile.")
    if not readiness.state_key or not readiness.state_fresh:
        raise ValueError("Safe-control sessions require a fresh normalized baseline state.")
    expected_source = profile.state_provider_id or profile.adapter_id
    if readiness.state_source != expected_source:
        raise ValueError(
            f"Baseline state source mismatch: expected {expected_source}, got {readiness.state_source}"
        )
    if readiness.change_needed is not True:
        raise ValueError("Safe-control target must differ from the fresh baseline state.")

    baseline_state: dict[str, Any] = {}
    for key, expected in profile.required_state.items():
        field = live.fields.get(key)
        if field is None or not field.fresh:
            raise ValueError(f"Required baseline state is missing or stale: {key}")
        if field.value != expected:
            raise ValueError(f"Required baseline state mismatch for {key}: expected {expected!r}, got {field.value!r}")
        baseline_state[key] = field.value

    baseline_parameters = state_parameters(profile.operation, readiness.current_value)
    recovery_commands = [
        SafeControlCommand(operation=profile.operation, parameters=baseline_parameters)
    ]
    for key, value in baseline_state.items():
        command = state_command(key, value)
        if command not in recovery_commands:
            recovery_commands.append(command)
    for command in recovery_commands:
        recovery_plan = plan_device_command(device, command.operation, command.parameters)
        if recovery_plan.adapter_id != profile.adapter_id:
            raise ValueError(f"Recovery operation is not handled by {profile.adapter_id}: {command.operation}")
    allowed_operations = {profile.operation, *(command.operation for command in recovery_commands)}
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return SafeControlSession(
        session_id=f"{profile.profile_id}:{device.id}",
        profile_id=profile.profile_id,
        created_at=now,
        device_id=device.id,
        device_name=device.display_name,
        adapter_id=profile.adapter_id,
        operation=profile.operation,
        state_provider_id=expected_source,
        target_parameters=plan.parameters,
        baseline_parameters=baseline_parameters,
        state_key=readiness.state_key,
        baseline_value=readiness.current_value,
        target_value=readiness.desired_value,
        baseline_state=baseline_state,
        recovery_commands=recovery_commands,
        allowed_operations=allowed_operations,
        expected_ip=profile.expected_ip,
        expected_mac=profile.expected_mac,
        expected_model=profile.expected_model,
    )


def validate_session_against_profile(
    session: SafeControlSession,
    profile: SafeControlProfile,
) -> None:
    if session.profile_id != profile.profile_id:
        raise ValueError("Session profile ID does not match the requested profile.")
    if session.device_id != profile.device_id:
        raise ValueError("Session device ID does not match the requested profile.")
    if session.adapter_id != profile.adapter_id:
        raise ValueError("Session adapter does not match the requested profile.")
    if session.operation != profile.operation:
        raise ValueError("Session operation does not match the requested profile.")
    if session.state_provider_id != (profile.state_provider_id or profile.adapter_id):
        raise ValueError("Session state provider does not match the requested profile.")
    if session.target_parameters != profile.target_parameters:
        raise ValueError("Session target parameters do not match the requested profile.")
    if session.baseline_state != profile.required_state:
        raise ValueError("Session baseline state does not match the requested profile.")
    if profile.operation not in session.allowed_operations:
        raise ValueError("Session does not allow the profile target operation.")
    if session.expected_model != profile.expected_model:
        raise ValueError("Session model binding does not match the requested profile.")
    if session.expected_ip != profile.expected_ip or session.expected_mac != profile.expected_mac:
        raise ValueError("Session identity binding does not match the requested profile.")


def expected_policy_scope(session: SafeControlSession) -> dict[str, set[str]]:
    return {
        "devices": {session.device_id},
        "adapters": {session.adapter_id},
        "operations": set(session.allowed_operations or {session.operation}),
    }
