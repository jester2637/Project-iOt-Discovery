from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DiscoverySource(StrEnum):
    NEIGHBOR = "neighbor"
    MDNS = "mdns"
    SSDP = "ssdp"
    BLE = "ble"
    KASA = "kasa"


class ServiceObservation(BaseModel):
    service_type: str
    name: str | None = None
    host: str | None = None
    port: int | None = None
    properties: dict[str, str] = Field(default_factory=dict)


class Observation(BaseModel):
    source: DiscoverySource
    observed_at: datetime = Field(default_factory=utcnow)
    names: set[str] = Field(default_factory=set)
    ip_addresses: set[str] = Field(default_factory=set)
    mac_addresses: set[str] = Field(default_factory=set)
    ble_addresses: set[str] = Field(default_factory=set)
    service_ids: set[str] = Field(default_factory=set)
    vendor: str | None = None
    model: str | None = None
    device_type: str | None = None
    services: list[ServiceObservation] = Field(default_factory=list)
    capabilities: set[str] = Field(default_factory=set)
    metadata: dict[str, Any] = Field(default_factory=dict)


class DeviceRecord(BaseModel):
    id: str
    created_at: datetime = Field(default_factory=utcnow)
    last_seen: datetime = Field(default_factory=utcnow)
    names: set[str] = Field(default_factory=set)
    ip_addresses: set[str] = Field(default_factory=set)
    mac_addresses: set[str] = Field(default_factory=set)
    ble_addresses: set[str] = Field(default_factory=set)
    service_ids: set[str] = Field(default_factory=set)
    vendor: str | None = None
    model: str | None = None
    device_type: str | None = None
    area: str | None = None
    services: list[ServiceObservation] = Field(default_factory=list)
    capabilities: set[str] = Field(default_factory=set)
    sources: set[DiscoverySource] = Field(default_factory=set)
    confidence: float = 0.0
    category: str = "unknown"
    category_confidence: float = 0.0
    category_evidence: list[str] = Field(default_factory=list)
    metadata: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @property
    def display_name(self) -> str:
        override_name = str(self.metadata.get("override", {}).get("name") or "").strip()
        if override_name:
            return override_name

        kasa_alias = str(self.metadata.get("kasa", {}).get("authenticated_alias") or "").strip()
        if kasa_alias:
            return kasa_alias

        def score(value: str) -> tuple[int, int, str]:
            lower = value.lower()
            penalty = 0
            if lower.endswith(".local") or lower.startswith("192-168-"):
                penalty += 100
            if lower in {"googlerpc", "defaultdomain"} or lower.startswith("amzn.dmgr:"):
                penalty += 100
            if "/" in value or "," in value:
                penalty += 60
            compact = value.replace("-", "").replace("_", "")
            if len(compact) >= 16 and all(char in "0123456789abcdefABCDEF" for char in compact):
                penalty += 80
            if len(compact) >= 12 and " " not in value:
                digit_count = sum(char.isdigit() for char in compact)
                alpha_count = sum(char.isalpha() for char in compact)
                if digit_count >= 8 and alpha_count >= 2 and compact.upper() == compact:
                    penalty += 70
            if len(value) > 30 and value.count("-") >= 2:
                penalty += 40
            return (penalty, len(value), lower)

        if self.names:
            return min(self.names, key=score)
        if self.ip_addresses:
            ipv4 = sorted(value for value in self.ip_addresses if ":" not in value)
            return ipv4[0] if ipv4 else sorted(self.ip_addresses)[0]
        if self.ble_addresses:
            return sorted(self.ble_addresses)[0]
        return self.id
