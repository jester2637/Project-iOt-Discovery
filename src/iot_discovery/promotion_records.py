from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field

from .promotion_proposals import ExecutableProfilePromotionProposal


class InertPromotionRecord(BaseModel):
    record_id: str
    promotion_proposal_id: str
    recorded_at: str
    inactive_profile_id: str
    proposal_id: str
    activation_decision_id: int
    activation_evidence_fingerprint: str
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
    structural_record_only: bool = True
    executable_profile_registered: bool = False
    executable_registry_linked: bool = False
    armable: bool = False
    promotion_supported: bool = False
    promotion_performed: bool = False
    activation_supported: bool = False
    activation_performed: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


def inert_promotion_record_id(proposal: ExecutableProfilePromotionProposal) -> str:
    canonical = json.dumps({
        "promotion_proposal_id": proposal.promotion_proposal_id,
        "activation_decision_id": proposal.activation_decision_id,
        "activation_evidence_fingerprint": proposal.activation_evidence_fingerprint,
    }, sort_keys=True, separators=(",", ":"))
    return "promotion-record-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]


def build_inert_promotion_record(
    proposal: ExecutableProfilePromotionProposal, *, recorded_at: str,
) -> InertPromotionRecord:
    return InertPromotionRecord(
        record_id=inert_promotion_record_id(proposal),
        promotion_proposal_id=proposal.promotion_proposal_id,
        recorded_at=recorded_at,
        inactive_profile_id=proposal.inactive_profile_id,
        proposal_id=proposal.proposal_id,
        activation_decision_id=proposal.activation_decision_id,
        activation_evidence_fingerprint=proposal.activation_evidence_fingerprint,
        device_id=proposal.device_id,
        device_name=proposal.device_name,
        adapter_id=proposal.adapter_id,
        operation=proposal.operation,
        protocol=proposal.protocol,
        state_provider_id=proposal.state_provider_id,
        expected_ip=proposal.expected_ip,
        expected_mac=proposal.expected_mac,
        expected_model=proposal.expected_model,
        required_capabilities=list(proposal.required_capabilities),
        required_state_keys=list(proposal.required_state_keys),
        target_parameters=dict(proposal.target_parameters),
        recovery_shape=list(proposal.recovery_shape),
    )


def render_inert_promotion_record(record: dict[str, Any]) -> dict[str, Any]:
    payload = dict(record)
    payload.update({
        "structural_record_only": True,
        "executable_profile_registered": False,
        "executable_registry_linked": False,
        "armable": False,
        "promotion_supported": False,
        "promotion_performed": False,
        "activation_supported": False,
        "activation_performed": False,
        "control_authority_granted": False,
        "device_mutation_performed": False,
    })
    return payload
