from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .promotion_proposals import ExecutableProfilePromotionProposalSet
from .promotion_records import inert_promotion_record_id


class InertPromotionRecordReadiness(BaseModel):
    record_id: str
    promotion_proposal_id: str
    inactive_profile_id: str
    device_id: str
    device_name: str
    adapter_id: str
    operation: str
    current: bool = False
    structural_match: bool = False
    blockers: list[str] = Field(default_factory=list)
    executable_profile_registered: bool = False
    executable_registry_linked: bool = False
    promotion_supported: bool = False
    promotion_performed: bool = False
    activation_supported: bool = False
    activation_performed: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class InertPromotionRecordReadinessSet(BaseModel):
    record_count: int = 0
    current_count: int = 0
    blocked_count: int = 0
    records: list[InertPromotionRecordReadiness] = Field(default_factory=list)
    read_only_assessment: bool = True
    executable_profile_registration_supported: bool = False
    promotion_supported: bool = False
    promotion_performed: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False


def assess_inert_promotion_record_readiness(
    records: list[dict[str, Any]],
    proposals: ExecutableProfilePromotionProposalSet,
) -> InertPromotionRecordReadinessSet:
    proposal_by_id = {item.promotion_proposal_id: item for item in proposals.proposals}
    rendered: list[InertPromotionRecordReadiness] = []
    for record in records:
        blockers: list[str] = []
        proposal_id = str(record.get("promotion_proposal_id") or "")
        proposal = proposal_by_id.get(proposal_id)
        structural_match = False
        if proposal is None:
            blockers.append("Recorded promotion proposal is no longer current and explicitly approved.")
        else:
            expected = {
                "record_id": inert_promotion_record_id(proposal),
                "promotion_proposal_id": proposal.promotion_proposal_id,
                "inactive_profile_id": proposal.inactive_profile_id,
                "proposal_id": proposal.proposal_id,
                "activation_decision_id": proposal.activation_decision_id,
                "activation_evidence_fingerprint": proposal.activation_evidence_fingerprint,
                "device_id": proposal.device_id,
                "device_name": proposal.device_name,
                "adapter_id": proposal.adapter_id,
                "operation": proposal.operation,
                "protocol": proposal.protocol,
                "state_provider_id": proposal.state_provider_id,
                "expected_ip": proposal.expected_ip,
                "expected_mac": proposal.expected_mac,
                "expected_model": proposal.expected_model,
                "required_capabilities": proposal.required_capabilities,
                "required_state_keys": proposal.required_state_keys,
                "target_parameters": proposal.target_parameters,
                "recovery_shape": proposal.recovery_shape,
            }
            mismatches = [key for key, value in expected.items() if record.get(key) != value]
            if mismatches:
                blockers.append("Stored promotion record structural binding changed: " + ", ".join(sorted(mismatches)) + ".")
            else:
                structural_match = True
        rendered.append(InertPromotionRecordReadiness(
            record_id=str(record.get("record_id") or ""),
            promotion_proposal_id=proposal_id,
            inactive_profile_id=str(record.get("inactive_profile_id") or ""),
            device_id=str(record.get("device_id") or ""),
            device_name=str(record.get("device_name") or ""),
            adapter_id=str(record.get("adapter_id") or ""),
            operation=str(record.get("operation") or ""),
            current=not blockers,
            structural_match=structural_match,
            blockers=blockers,
        ))
    rendered.sort(key=lambda item: (item.device_name.lower(), item.adapter_id, item.operation, item.record_id))
    return InertPromotionRecordReadinessSet(
        record_count=len(rendered),
        current_count=sum(item.current for item in rendered),
        blocked_count=sum(not item.current for item in rendered),
        records=rendered,
    )
