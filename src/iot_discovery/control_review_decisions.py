from __future__ import annotations

import hashlib
import json
from typing import Any

from .control_review import ControlReviewCandidate, ControlReviewQueue


REVIEW_DECISIONS = frozenset({"approved", "rejected"})


def candidate_review_evidence(candidate: ControlReviewCandidate) -> dict[str, Any]:
    """Return structural evidence that a human review is actually approving."""
    return {
        "device_id": candidate.device_id,
        "operation": candidate.operation,
        "adapter_id": candidate.adapter_id,
        "protocol": candidate.protocol,
        "required_capabilities": sorted(candidate.required_capabilities),
        "expected_ip": candidate.expected_ip,
        "expected_mac": candidate.expected_mac,
        "expected_model": candidate.expected_model,
        "state_key": candidate.state_key,
        "state_source": candidate.state_source,
        "recovery_shape": [
            {
                "operation": str(item.get("operation")),
                "parameter_keys": sorted((item.get("parameters") or {}).keys()),
            }
            for item in candidate.recovery_commands
            if item.get("operation")
        ],
        "companion_state_keys": sorted(candidate.companion_state),
        "executor_implemented": candidate.executor_implemented,
    }


def candidate_review_fingerprint(candidate: ControlReviewCandidate) -> str:
    evidence = candidate_review_evidence(candidate)
    canonical = json.dumps(evidence, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _decision_key(item: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(item.get("device_id") or ""),
        str(item.get("adapter_id") or ""),
        str(item.get("operation") or ""),
    )


def latest_review_decisions(records: list[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    latest: dict[tuple[str, str, str], dict[str, Any]] = {}
    for record in sorted(records, key=lambda row: int(row.get("id") or 0), reverse=True):
        latest.setdefault(_decision_key(record), record)
    return latest


def decorate_control_review_queue(
    queue: ControlReviewQueue,
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    payload = queue.model_dump(mode="json")
    latest = latest_review_decisions(records)
    counts = {"unreviewed": 0, "approved": 0, "rejected": 0, "stale": 0}
    decorated: list[dict[str, Any]] = []
    for candidate, rendered in zip(queue.candidates, payload["candidates"], strict=True):
        fingerprint = candidate_review_fingerprint(candidate)
        record = latest.get((candidate.device_id, candidate.adapter_id, candidate.operation))
        status = "unreviewed"
        evidence_current = False
        if record is not None:
            evidence_current = str(record.get("evidence_fingerprint")) == fingerprint
            if evidence_current and record.get("decision") in REVIEW_DECISIONS:
                status = str(record["decision"])
            else:
                status = "stale"
        counts[status] += 1
        rendered.update({
            "evidence_fingerprint": fingerprint,
            "review_status": status,
            "review_evidence_current": evidence_current,
            "review_decision_id": int(record["id"]) if record else None,
            "reviewed_at": record.get("reviewed_at") if record else None,
            "review_note": record.get("note") if record else None,
            "reviewed_fingerprint": record.get("evidence_fingerprint") if record else None,
            "profile_registered": False,
            "control_authority_granted": False,
        })
        decorated.append(rendered)
    payload["candidates"] = decorated
    payload.update({
        "unreviewed_count": counts["unreviewed"],
        "approved_count": counts["approved"],
        "rejected_count": counts["rejected"],
        "stale_review_count": counts["stale"],
        "profile_creation_performed": False,
        "control_authority_granted": False,
    })
    return payload
