from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field

from .activation_decisions import activation_decision_fingerprint, latest_activation_decisions
from .inactive_profile_readiness import InactiveProfileReadinessSet


class ExecutableProfilePromotionProposal(BaseModel):
    promotion_proposal_id: str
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
    structural_preview_only: bool = True
    executable_profile_registered: bool = False
    promotion_supported: bool = False
    promotion_performed: bool = False
    activation_supported: bool = False
    activation_performed: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


class ExecutableProfilePromotionProposalSet(BaseModel):
    proposal_count: int = 0
    proposals: list[ExecutableProfilePromotionProposal] = Field(default_factory=list)
    structural_preview_only: bool = True
    executable_profile_registration_supported: bool = False
    promotion_supported: bool = False
    promotion_performed: bool = False
    activation_supported: bool = False
    activation_performed: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


def _proposal_id(profile: dict[str, Any], decision: dict[str, Any], fingerprint: str) -> str:
    canonical = json.dumps({
        "inactive_profile_id": str(profile.get("profile_id") or ""),
        "proposal_id": str(profile.get("proposal_id") or ""),
        "activation_decision_id": int(decision.get("id") or 0),
        "activation_evidence_fingerprint": fingerprint,
    }, sort_keys=True, separators=(",", ":"))
    return "promotion-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]


def build_executable_profile_promotion_proposals(
    records: list[dict[str, Any]],
    readiness: InactiveProfileReadinessSet,
    activation_decisions: list[dict[str, Any]],
) -> ExecutableProfilePromotionProposalSet:
    current_ids = {item.profile_id for item in readiness.profiles if item.current}
    latest = latest_activation_decisions(activation_decisions)
    proposals: list[ExecutableProfilePromotionProposal] = []
    for profile in records:
        profile_id = str(profile.get("profile_id") or "")
        if profile_id not in current_ids:
            continue
        decision = latest.get(profile_id)
        if not decision or decision.get("decision") != "approved":
            continue
        fingerprint = activation_decision_fingerprint(profile)
        if str(decision.get("evidence_fingerprint") or "") != fingerprint:
            continue
        proposals.append(ExecutableProfilePromotionProposal(
            promotion_proposal_id=_proposal_id(profile, decision, fingerprint),
            inactive_profile_id=profile_id,
            proposal_id=str(profile.get("proposal_id") or ""),
            activation_decision_id=int(decision["id"]),
            activation_evidence_fingerprint=fingerprint,
            device_id=str(profile.get("device_id") or ""),
            device_name=str(profile.get("device_name") or ""),
            adapter_id=str(profile.get("adapter_id") or ""),
            operation=str(profile.get("operation") or ""),
            protocol=str(profile.get("protocol") or ""),
            state_provider_id=profile.get("state_provider_id"),
            expected_ip=profile.get("expected_ip"), expected_mac=profile.get("expected_mac"),
            expected_model=profile.get("expected_model"),
            required_capabilities=list(profile.get("required_capabilities") or []),
            required_state_keys=list(profile.get("required_state_keys") or []),
            target_parameters=dict(profile.get("target_parameters") or {}),
            recovery_shape=list(profile.get("recovery_shape") or []),
        ))
    proposals.sort(key=lambda item: (item.device_name.lower(), item.adapter_id, item.operation, item.promotion_proposal_id))
    return ExecutableProfilePromotionProposalSet(proposal_count=len(proposals), proposals=proposals)
