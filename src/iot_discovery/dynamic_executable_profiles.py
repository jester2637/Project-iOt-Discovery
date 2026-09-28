from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field

from .control_sessions import SafeControlProfile
from .executable_profile_registration import ExecutableProfileRegistrationContract
from .runtime_baseline_binding import ExecutableProfileRuntimeBaselineBinding


class DynamicExecutableProfileRecord(BaseModel):
    profile_id: str
    registration_contract_id: str
    promotion_record_id: str
    candidate_profile_id: str
    registered_at: str
    activation_decision_id: int
    activation_evidence_fingerprint: str
    profile: SafeControlProfile
    recovery_shape: list[dict[str, Any]] = Field(default_factory=list)
    dynamic_registry_linked: bool = True
    execution_lookup_linked: bool = False
    active: bool = False
    armable: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicExecutableProfileRegistryView(BaseModel):
    count: int = 0
    profiles: list[DynamicExecutableProfileRecord] = Field(default_factory=list)
    dynamic_registry_present: bool = True
    execution_lookup_linked: bool = False
    physical_control_enabled: bool = False
    armable_count: int = 0
    control_authority_granted: bool = False


def _dynamic_profile_id(
    contract: ExecutableProfileRegistrationContract,
    binding: ExecutableProfileRuntimeBaselineBinding,
) -> str:
    canonical = json.dumps(
        {
            "registration_contract_id": contract.registration_contract_id,
            "promotion_record_id": contract.promotion_record_id,
            "candidate_profile_id": contract.candidate.candidate_profile_id,
            "bound_state_values": binding.bound_state_values,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return "dynamic-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]


def build_dynamic_executable_profile_record(
    contract: ExecutableProfileRegistrationContract,
    binding: ExecutableProfileRuntimeBaselineBinding,
    *,
    registered_at: str,
) -> DynamicExecutableProfileRecord:
    if not contract.record_current:
        raise ValueError("Executable-profile registration requires a current promotion record.")
    if binding.registration_contract_id != contract.registration_contract_id:
        raise ValueError("Runtime baseline binding is for a different registration contract.")
    if binding.candidate_profile_id != contract.candidate.candidate_profile_id:
        raise ValueError("Runtime baseline binding is for a different candidate profile.")
    if binding.promotion_record_id != contract.promotion_record_id:
        raise ValueError("Runtime baseline binding is for a different promotion record.")
    if not binding.binding_ready:
        raise ValueError("Executable-profile registration requires a ready runtime baseline binding.")

    candidate = contract.candidate
    required_keys = set(candidate.required_state_keys)
    bound_keys = set(binding.bound_state_values)
    if bound_keys != required_keys:
        raise ValueError("Runtime baseline values do not exactly match the required state keys.")

    profile_id = _dynamic_profile_id(contract, binding)
    profile = SafeControlProfile(
        profile_id=profile_id,
        display_name=candidate.display_name,
        device_id=candidate.device_id,
        adapter_id=candidate.adapter_id,
        operation=candidate.operation,
        state_provider_id=candidate.state_provider_id,
        target_parameters=dict(candidate.target_parameters),
        expected_ip=candidate.expected_ip,
        expected_mac=candidate.expected_mac,
        expected_model=candidate.expected_model,
        required_capabilities=set(candidate.required_capabilities),
        required_state=dict(binding.bound_state_values),
    )
    return DynamicExecutableProfileRecord(
        profile_id=profile_id,
        registration_contract_id=contract.registration_contract_id,
        promotion_record_id=contract.promotion_record_id,
        candidate_profile_id=candidate.candidate_profile_id,
        registered_at=registered_at,
        activation_decision_id=contract.activation_decision_id,
        activation_evidence_fingerprint=contract.activation_evidence_fingerprint,
        profile=profile,
        recovery_shape=list(candidate.recovery_shape),
    )


def render_dynamic_executable_profile(record: dict[str, Any]) -> dict[str, Any]:
    return DynamicExecutableProfileRecord.model_validate(record).model_dump(mode="json")


def build_dynamic_executable_profile_registry_view(
    records: list[dict[str, Any]],
) -> DynamicExecutableProfileRegistryView:
    profiles = [DynamicExecutableProfileRecord.model_validate(item) for item in records]
    profiles.sort(key=lambda item: (item.profile.display_name.lower(), item.profile_id))
    return DynamicExecutableProfileRegistryView(count=len(profiles), profiles=profiles)
