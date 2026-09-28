from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field

from .control_profile_proposals import ReviewedProfileProposal
from .control_target_contracts import ProposalTargetContract, validate_proposal_target


class InactiveReviewedProfile(BaseModel):
    profile_id: str
    proposal_id: str
    registered_at: str
    review_decision_id: int
    evidence_fingerprint: str
    device_id: str
    device_name: str
    adapter_id: str
    operation: str
    protocol: str
    state_provider_id: str | None = None
    expected_ip: str | None = None
    expected_mac: str | None = None
    expected_model: str | None = None
    required_capabilities: list[str] = Field(default_factory=list)
    required_state_keys: list[str] = Field(default_factory=list)
    target_parameters: dict[str, Any] = Field(default_factory=dict)
    recovery_shape: list[dict[str, Any]] = Field(default_factory=list)
    active: bool = False
    armed: bool = False
    activation_supported: bool = False
    control_authority_granted: bool = False


def inactive_profile_id(proposal: ReviewedProfileProposal, target_parameters: dict[str, Any]) -> str:
    canonical = json.dumps({
        'proposal_id': proposal.proposal_id,
        'evidence_fingerprint': proposal.evidence_fingerprint,
        'target_parameters': target_parameters,
    }, sort_keys=True, separators=(',', ':'))
    return 'inactive-' + hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:20]


def validate_inactive_profile_registration(
    proposal: ReviewedProfileProposal,
    contract: ProposalTargetContract,
    target_parameters: dict[str, Any],
) -> dict[str, Any]:
    if proposal.proposal_id != contract.proposal_id:
        raise ValueError("Target contract is bound to a different reviewed proposal.")
    validation = validate_proposal_target(contract, target_parameters)
    if not validation.valid:
        raise ValueError(" ".join(validation.errors))
    return dict(validation.canonical_parameters)



def render_inactive_profile_record(record: dict[str, Any]) -> dict[str, Any]:
    payload = dict(record)
    payload.update({
        'active': False,
        'armed': False,
        'activation_supported': False,
        'control_authority_granted': False,
    })
    return payload
