from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .dynamic_executable_profiles import DynamicExecutableProfileRecord
from .executable_profile_registration import ExecutableProfileRegistrationContractSet
from .runtime_baseline_binding import ExecutableProfileRuntimeBaselineBindingSet


class DynamicExecutableProfileReadiness(BaseModel):
    profile_id: str
    registration_contract_id: str
    promotion_record_id: str
    candidate_profile_id: str
    device_id: str
    adapter_id: str
    operation: str
    current_registration_contract: bool = False
    evidence_match: bool = False
    structural_match: bool = False
    runtime_baseline_ready: bool = False
    runtime_baseline_matches_registered_state: bool = False
    blockers: list[str] = Field(default_factory=list)
    current: bool = False
    read_only_assessment: bool = True
    execution_lookup_linked: bool = False
    execution_link_supported: bool = False
    armable: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class DynamicExecutableProfileReadinessSet(BaseModel):
    profile_count: int = 0
    current_count: int = 0
    blocked_count: int = 0
    profiles: list[DynamicExecutableProfileReadiness] = Field(default_factory=list)
    read_only_assessment: bool = True
    execution_lookup_linked: bool = False
    execution_link_supported: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False


def _structural_match(
    record: DynamicExecutableProfileRecord,
    contract: Any,
) -> bool:
    candidate = contract.candidate
    profile = record.profile
    return (
        profile.device_id == candidate.device_id
        and profile.adapter_id == candidate.adapter_id
        and profile.operation == candidate.operation
        and profile.state_provider_id == candidate.state_provider_id
        and profile.target_parameters == candidate.target_parameters
        and profile.expected_ip == candidate.expected_ip
        and profile.expected_mac == candidate.expected_mac
        and profile.expected_model == candidate.expected_model
        and profile.required_capabilities == set(candidate.required_capabilities)
        and set(profile.required_state) == set(candidate.required_state_keys)
        and record.recovery_shape == candidate.recovery_shape
    )


def assess_dynamic_executable_profile_readiness(
    records: list[dict[str, Any]],
    contracts: ExecutableProfileRegistrationContractSet,
    bindings: ExecutableProfileRuntimeBaselineBindingSet,
) -> DynamicExecutableProfileReadinessSet:
    contract_by_id = {
        item.registration_contract_id: item for item in contracts.contracts
    }
    binding_by_id = {
        item.registration_contract_id: item for item in bindings.bindings
    }
    results: list[DynamicExecutableProfileReadiness] = []

    for raw in records:
        record = DynamicExecutableProfileRecord.model_validate(raw)
        blockers: list[str] = []
        contract = contract_by_id.get(record.registration_contract_id)
        current_contract = bool(contract and contract.record_current)
        if contract is None:
            blockers.append("Current executable-profile registration contract is missing.")
        elif not contract.record_current:
            blockers.append("Current executable-profile registration contract is not current.")
        evidence_match = bool(
            contract
            and record.promotion_record_id == contract.promotion_record_id
            and record.candidate_profile_id == contract.candidate.candidate_profile_id
            and record.activation_decision_id == contract.activation_decision_id
            and record.activation_evidence_fingerprint == contract.activation_evidence_fingerprint
        )
        if contract is not None and not evidence_match:
            blockers.append("Registered activation/promotion evidence no longer matches the current contract.")

        structural_match = bool(contract and _structural_match(record, contract))
        if contract is not None and not structural_match:
            blockers.append("Registered executable-profile structure no longer matches the current candidate.")

        binding = binding_by_id.get(record.registration_contract_id)
        baseline_ready = bool(binding and binding.binding_ready)
        if binding is None:
            blockers.append("Current runtime baseline binding is missing.")
        elif not binding.binding_ready:
            blockers.extend(binding.blockers or ["Current runtime baseline binding is not ready."])

        baseline_matches = bool(
            binding
            and binding.binding_ready
            and binding.bound_state_values == record.profile.required_state
        )
        if binding is not None and binding.binding_ready and not baseline_matches:
            blockers.append("Fresh runtime baseline no longer matches the baseline captured at registration.")

        current = bool(
            current_contract and evidence_match and structural_match
            and baseline_ready and baseline_matches and not blockers
        )
        results.append(DynamicExecutableProfileReadiness(
            profile_id=record.profile_id,
            registration_contract_id=record.registration_contract_id,
            promotion_record_id=record.promotion_record_id,
            candidate_profile_id=record.candidate_profile_id,
            device_id=record.profile.device_id,
            adapter_id=record.profile.adapter_id,
            operation=record.profile.operation,
            current_registration_contract=current_contract,
            evidence_match=evidence_match,
            structural_match=structural_match,
            runtime_baseline_ready=baseline_ready,
            runtime_baseline_matches_registered_state=baseline_matches,
            blockers=blockers,
            current=current,
        ))

    results.sort(key=lambda item: (item.device_id, item.profile_id))
    return DynamicExecutableProfileReadinessSet(
        profile_count=len(results),
        current_count=sum(item.current for item in results),
        blocked_count=sum(not item.current for item in results),
        profiles=results,
    )
