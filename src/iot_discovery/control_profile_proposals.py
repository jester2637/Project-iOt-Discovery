from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field

from .control_review import ControlReviewCandidate, ControlReviewQueue
from .control_review_decisions import candidate_review_fingerprint, latest_review_decisions


class RecoveryCommandShape(BaseModel):
    operation: str
    parameter_keys: list[str] = Field(default_factory=list)


class ReviewedProfileProposal(BaseModel):
    proposal_id: str
    review_decision_id: int
    reviewed_at: str | None = None
    review_note: str | None = None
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
    state_key: str | None = None
    required_state_keys: list[str] = Field(default_factory=list)
    target_parameter_keys: list[str] = Field(default_factory=list)
    recovery_shape: list[RecoveryCommandShape] = Field(default_factory=list)
    structural_preview_only: bool = True
    target_parameters_selected: bool = False
    profile_registered: bool = False
    registration_ready: bool = False
    automatic_registration_allowed: bool = False
    control_authority_granted: bool = False


class ReviewedProfileProposalSet(BaseModel):
    proposal_count: int = 0
    approved_current_count: int = 0
    proposals: list[ReviewedProfileProposal] = Field(default_factory=list)
    structural_preview_only: bool = True
    profile_creation_performed: bool = False
    automatic_profile_creation_allowed: bool = False
    control_authority_granted: bool = False


def _review_key(candidate: ControlReviewCandidate) -> tuple[str, str, str]:
    return candidate.device_id, candidate.adapter_id, candidate.operation


def _recovery_shape(candidate: ControlReviewCandidate) -> list[RecoveryCommandShape]:
    return [
        RecoveryCommandShape(
            operation=str(item.get("operation") or ""),
            parameter_keys=sorted((item.get("parameters") or {}).keys()),
        )
        for item in candidate.recovery_commands
        if item.get("operation")
    ]


def _target_parameter_keys(candidate: ControlReviewCandidate) -> list[str]:
    matches = [
        sorted((item.get("parameters") or {}).keys())
        for item in candidate.recovery_commands
        if item.get("operation") == candidate.operation
    ]
    if not matches:
        return []
    canonical = matches[0]
    if any(item != canonical for item in matches[1:]):
        return []
    return canonical


def _proposal_id(candidate: ControlReviewCandidate, fingerprint: str) -> str:
    identity = {
        "device_id": candidate.device_id,
        "adapter_id": candidate.adapter_id,
        "operation": candidate.operation,
        "evidence_fingerprint": fingerprint,
    }
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"reviewed-{digest[:20]}"


def build_reviewed_profile_proposals(
    queue: ControlReviewQueue,
    records: list[dict[str, Any]],
) -> ReviewedProfileProposalSet:
    latest = latest_review_decisions(records)
    proposals: list[ReviewedProfileProposal] = []
    for candidate in queue.candidates:
        record = latest.get(_review_key(candidate))
        if record is None or record.get("decision") != "approved":
            continue
        fingerprint = candidate_review_fingerprint(candidate)
        if str(record.get("evidence_fingerprint") or "") != fingerprint:
            continue
        if not candidate.ready_for_review:
            continue

        required_state_keys = []
        if candidate.state_key:
            required_state_keys.append(candidate.state_key)
        required_state_keys.extend(
            key for key in sorted(candidate.companion_state)
            if key not in required_state_keys
        )
        proposals.append(ReviewedProfileProposal(
            proposal_id=_proposal_id(candidate, fingerprint),
            review_decision_id=int(record["id"]),
            reviewed_at=record.get("reviewed_at"),
            review_note=record.get("note"),
            evidence_fingerprint=fingerprint,
            device_id=candidate.device_id,
            device_name=candidate.device_name,
            adapter_id=candidate.adapter_id,
            operation=candidate.operation,
            protocol=candidate.protocol,
            state_provider_id=candidate.state_source,
            expected_ip=candidate.expected_ip,
            expected_mac=candidate.expected_mac,
            expected_model=candidate.expected_model,
            required_capabilities=sorted(candidate.required_capabilities),
            state_key=candidate.state_key,
            required_state_keys=required_state_keys,
            target_parameter_keys=_target_parameter_keys(candidate),
            recovery_shape=_recovery_shape(candidate),
        ))

    proposals.sort(key=lambda item: (
        item.device_name.lower(), item.adapter_id, item.operation, item.proposal_id
    ))
    return ReviewedProfileProposalSet(
        proposal_count=len(proposals),
        approved_current_count=len(proposals),
        proposals=proposals,
    )
