from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .control_profile_proposals import ReviewedProfileProposal, ReviewedProfileProposalSet
from .control_target_contracts import ProposalTargetContractSet, validate_proposal_target


class InactiveProfileReadiness(BaseModel):
    profile_id: str
    proposal_id: str
    device_id: str
    device_name: str
    adapter_id: str
    operation: str
    current: bool = False
    structural_match: bool = False
    target_contract_valid: bool = False
    blockers: list[str] = Field(default_factory=list)
    activation_supported: bool = False
    activation_performed: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class InactiveProfileReadinessSet(BaseModel):
    profile_count: int = 0
    current_count: int = 0
    blocked_count: int = 0
    profiles: list[InactiveProfileReadiness] = Field(default_factory=list)
    read_only_assessment: bool = True
    activation_supported: bool = False
    control_authority_granted: bool = False


def _recovery_shape(proposal: ReviewedProfileProposal) -> list[dict[str, Any]]:
    return [item.model_dump(mode="json") for item in proposal.recovery_shape]


def assess_inactive_profile_readiness(
    records: list[dict[str, Any]],
    proposals: ReviewedProfileProposalSet,
    contracts: ProposalTargetContractSet,
) -> InactiveProfileReadinessSet:
    proposal_by_id = {item.proposal_id: item for item in proposals.proposals}
    contract_by_id = {item.proposal_id: item for item in contracts.contracts}
    rendered: list[InactiveProfileReadiness] = []
    for record in records:
        blockers: list[str] = []
        proposal_id = str(record.get("proposal_id") or "")
        proposal = proposal_by_id.get(proposal_id)
        structural_match = False
        target_valid = False
        if proposal is None:
            blockers.append("Reviewed profile proposal is no longer current.")
        else:
            expected = {
                "review_decision_id": proposal.review_decision_id,
                "evidence_fingerprint": proposal.evidence_fingerprint,
                "device_id": proposal.device_id,
                "adapter_id": proposal.adapter_id,
                "operation": proposal.operation,
                "protocol": proposal.protocol,
                "state_provider_id": proposal.state_provider_id,
                "expected_ip": proposal.expected_ip,
                "expected_mac": proposal.expected_mac,
                "expected_model": proposal.expected_model,
                "required_capabilities": proposal.required_capabilities,
                "required_state_keys": proposal.required_state_keys,
                "recovery_shape": _recovery_shape(proposal),
            }
            mismatches = [key for key, value in expected.items() if record.get(key) != value]
            if mismatches:
                blockers.append("Stored profile structural binding changed: " + ", ".join(sorted(mismatches)) + ".")
            else:
                structural_match = True
            contract = contract_by_id.get(proposal_id)
            if contract is None:
                blockers.append("Current target contract is unavailable.")
            else:
                validation = validate_proposal_target(contract, dict(record.get("target_parameters") or {}))
                if validation.valid:
                    target_valid = True
                else:
                    blockers.extend(validation.errors)
        current = not blockers
        rendered.append(InactiveProfileReadiness(
            profile_id=str(record.get("profile_id") or ""), proposal_id=proposal_id,
            device_id=str(record.get("device_id") or ""), device_name=str(record.get("device_name") or ""),
            adapter_id=str(record.get("adapter_id") or ""), operation=str(record.get("operation") or ""),
            current=current, structural_match=structural_match, target_contract_valid=target_valid, blockers=blockers,
        ))
    rendered.sort(key=lambda item: (item.device_name.lower(), item.adapter_id, item.operation, item.profile_id))
    return InactiveProfileReadinessSet(
        profile_count=len(rendered), current_count=sum(item.current for item in rendered),
        blocked_count=sum(not item.current for item in rendered), profiles=rendered,
    )
