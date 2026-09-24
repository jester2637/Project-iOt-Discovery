from __future__ import annotations

import re
from difflib import SequenceMatcher

from pydantic import BaseModel, Field

from .models import DeviceRecord


class IdentityCandidate(BaseModel):
    left_device_id: str
    right_device_id: str
    left_name: str
    right_name: str
    confidence: float
    evidence: list[str] = Field(default_factory=list)


def _normalized_name(value: str) -> str:
    value = re.sub(r"^\[[^]]+\]\s*", "", value.strip().lower())
    value = value.removesuffix(".local")
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def _adjacent_mac(left: set[str], right: set[str]) -> bool:
    for first in left:
        first_parts = first.lower().split(":")
        if len(first_parts) != 6:
            continue
        for second in right:
            second_parts = second.lower().split(":")
            if len(second_parts) != 6:
                continue
            if first_parts[:5] != second_parts[:5]:
                continue
            try:
                if abs(int(first_parts[5], 16) - int(second_parts[5], 16)) <= 4:
                    return True
            except ValueError:
                continue
    return False


def _cross_transport(left: DeviceRecord, right: DeviceRecord) -> bool:
    left_ble = bool(left.ble_addresses)
    right_ble = bool(right.ble_addresses)
    left_lan = bool(left.ip_addresses or left.mac_addresses)
    right_lan = bool(right.ip_addresses or right.mac_addresses)
    return (left_ble and right_lan) or (right_ble and left_lan)


def score_candidate(left: DeviceRecord, right: DeviceRecord) -> IdentityCandidate | None:
    if left.id == right.id or not _cross_transport(left, right):
        return None
    if left.ip_addresses & right.ip_addresses:
        return None
    if left.mac_addresses & right.mac_addresses:
        return None
    if left.service_ids & right.service_ids:
        return None

    score = 0.0
    evidence: list[str] = []
    left_name = _normalized_name(left.display_name)
    right_name = _normalized_name(right.display_name)
    if left_name and right_name:
        if left_name == right_name:
            score += 0.55
            evidence.append("normalized_name_match")
        elif SequenceMatcher(None, left_name, right_name).ratio() >= 0.92:
            score += 0.40
            evidence.append("strong_name_similarity")

    if left.model and right.model and left.model.lower() == right.model.lower():
        score += 0.25
        evidence.append("model_match")
    if left.vendor and right.vendor and left.vendor.lower() == right.vendor.lower():
        score += 0.15
        evidence.append("vendor_match")

    if _adjacent_mac(left.ble_addresses, right.mac_addresses) or _adjacent_mac(
        right.ble_addresses, left.mac_addresses
    ):
        score += 0.30
        evidence.append("adjacent_cross_transport_mac")
    if left.category != "unknown" and left.category == right.category:
        score += 0.05
        evidence.append(f"category_match:{left.category}")
    if left.device_type and left.device_type == right.device_type:
        score += 0.05
        evidence.append(f"device_type_match:{left.device_type}")

    if score <= 0:
        return None
    return IdentityCandidate(
        left_device_id=left.id,
        right_device_id=right.id,
        left_name=left.display_name,
        right_name=right.display_name,
        confidence=round(min(score, 0.99), 2),
        evidence=evidence,
    )


def find_identity_candidates(
    devices: list[DeviceRecord], *, min_confidence: float = 0.65, limit: int = 100,
) -> list[IdentityCandidate]:
    candidates: list[IdentityCandidate] = []
    for index, left in enumerate(devices):
        for right in devices[index + 1 :]:
            candidate = score_candidate(left, right)
            if candidate is None or candidate.confidence < min_confidence:
                continue
            candidates.append(candidate)
    candidates.sort(key=lambda item: (-item.confidence, item.left_name.lower(), item.right_name.lower()))
    return candidates[: max(1, min(limit, 500))]
