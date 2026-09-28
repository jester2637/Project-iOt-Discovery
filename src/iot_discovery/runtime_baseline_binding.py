from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .executable_profile_registration import ExecutableProfileRegistrationContractSet
from .live_state import DeviceLiveState


class RuntimeBaselineFieldBinding(BaseModel):
    state_key: str
    value: Any = None
    source: str | None = None
    observed_at: str | None = None
    fresh: bool = False
    source_matches: bool = False


class ExecutableProfileRuntimeBaselineBinding(BaseModel):
    registration_contract_id: str
    candidate_profile_id: str
    promotion_record_id: str
    device_id: str
    expected_state_provider: str
    required_state_keys: list[str] = Field(default_factory=list)
    bound_state_values: dict[str, Any] = Field(default_factory=dict)
    fields: list[RuntimeBaselineFieldBinding] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    binding_ready: bool = False
    read_only_transient: bool = True
    baseline_persisted: bool = False
    executable_profile_registered: bool = False
    executable_registry_linked: bool = False
    command_planned: bool = False
    armable: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class ExecutableProfileRuntimeBaselineBindingSet(BaseModel):
    binding_count: int = 0
    ready_count: int = 0
    blocked_count: int = 0
    bindings: list[ExecutableProfileRuntimeBaselineBinding] = Field(default_factory=list)
    read_only_transient: bool = True
    baseline_persistence_supported: bool = False
    executable_registry_mutation_supported: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False


def bind_executable_profile_runtime_baselines(
    contracts: ExecutableProfileRegistrationContractSet,
    snapshots: dict[str, DeviceLiveState],
) -> ExecutableProfileRuntimeBaselineBindingSet:
    bindings: list[ExecutableProfileRuntimeBaselineBinding] = []
    for contract in contracts.contracts:
        candidate = contract.candidate
        expected_source = candidate.state_provider_id or candidate.adapter_id
        blockers: list[str] = []
        fields: list[RuntimeBaselineFieldBinding] = []
        bound: dict[str, Any] = {}
        if not contract.record_current:
            blockers.append("Promotion record readiness is not current.")
        snapshot = snapshots.get(candidate.device_id)
        if snapshot is None or not snapshot.available:
            blockers.append("No normalized live-state snapshot is available for the candidate device.")
        for key in candidate.required_state_keys:
            field = snapshot.fields.get(key) if snapshot is not None else None
            if field is None:
                fields.append(RuntimeBaselineFieldBinding(state_key=key))
                blockers.append(f"Required baseline state is missing: {key}.")
                continue
            source_matches = field.source == expected_source
            fields.append(RuntimeBaselineFieldBinding(
                state_key=key, value=field.value, source=field.source,
                observed_at=field.observed_at.isoformat(), fresh=field.fresh,
                source_matches=source_matches,
            ))
            if not field.fresh:
                blockers.append(f"Required baseline state is stale: {key}.")
            if not source_matches:
                blockers.append(
                    f"Required baseline state source mismatch for {key}: expected {expected_source}, got {field.source}."
                )
            if field.fresh and source_matches:
                bound[key] = field.value
        if candidate.required_state_keys and len(bound) != len(candidate.required_state_keys):
            bound = {}
        binding_ready = not blockers
        bindings.append(ExecutableProfileRuntimeBaselineBinding(
            registration_contract_id=contract.registration_contract_id,
            candidate_profile_id=candidate.candidate_profile_id,
            promotion_record_id=contract.promotion_record_id,
            device_id=candidate.device_id,
            expected_state_provider=expected_source,
            required_state_keys=list(candidate.required_state_keys),
            bound_state_values=bound,
            fields=fields,
            blockers=blockers,
            binding_ready=binding_ready,
        ))
    bindings.sort(key=lambda item: (item.device_id, item.registration_contract_id))
    return ExecutableProfileRuntimeBaselineBindingSet(
        binding_count=len(bindings),
        ready_count=sum(item.binding_ready for item in bindings),
        blocked_count=sum(not item.binding_ready for item in bindings),
        bindings=bindings,
    )
