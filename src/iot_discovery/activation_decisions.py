from __future__ import annotations

import hashlib
import json
from typing import Any


ACTIVATION_DECISIONS = frozenset({"approved", "rejected"})


def activation_decision_evidence(profile: dict[str, Any]) -> dict[str, Any]:
    """Return immutable profile evidence covered by a human activation decision."""
    return {
        "profile_id": str(profile.get("profile_id") or ""),
        "proposal_id": str(profile.get("proposal_id") or ""),
        "review_decision_id": int(profile.get("review_decision_id") or 0),
        "evidence_fingerprint": str(profile.get("evidence_fingerprint") or ""),
        "device_id": str(profile.get("device_id") or ""),
        "adapter_id": str(profile.get("adapter_id") or ""),
        "operation": str(profile.get("operation") or ""),
        "protocol": str(profile.get("protocol") or ""),
        "state_provider_id": profile.get("state_provider_id"),
        "expected_ip": profile.get("expected_ip"),
        "expected_mac": profile.get("expected_mac"),
        "expected_model": profile.get("expected_model"),
        "required_capabilities": sorted(profile.get("required_capabilities") or []),
        "required_state_keys": sorted(profile.get("required_state_keys") or []),
        "target_parameters": dict(profile.get("target_parameters") or {}),
        "recovery_shape": list(profile.get("recovery_shape") or []),
    }


def activation_decision_fingerprint(profile: dict[str, Any]) -> str:
    canonical = json.dumps(
        activation_decision_evidence(profile), sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def latest_activation_decisions(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for record in sorted(records, key=lambda row: int(row.get("id") or 0), reverse=True):
        profile_id = str(record.get("profile_id") or "")
        if profile_id:
            latest.setdefault(profile_id, record)
    return latest
