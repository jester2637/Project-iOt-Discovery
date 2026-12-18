from __future__ import annotations

from collections import defaultdict
from typing import Any

from .models import DeviceRecord, DiscoverySource
from .registry import _eui64_mac_address


def _mdns_service_key(service: Any) -> str | None:
    service_type = str(getattr(service, "service_type", "") or "").strip().lower()
    name = str(getattr(service, "name", "") or "").strip().rstrip(".").lower()
    host = str(getattr(service, "host", "") or "").strip().rstrip(".").lower()
    if not service_type.endswith(".local.") or not name or not host:
        return None
    return f"{service_type}|{name}|{host}"


def device_identity_integrity_report(devices: list[DeviceRecord]) -> dict[str, Any]:
    """Audit current discovered-device identity without mutating registry state."""
    issues: list[dict[str, Any]] = []

    mdns_key_owners: dict[str, set[str]] = defaultdict(set)
    mac_owners: dict[str, set[str]] = defaultdict(set)
    weak_mdns: list[str] = []

    for device in devices:
        for mac in device.mac_addresses:
            mac_owners[mac.lower()].add(device.id)
        for service in device.services:
            key = _mdns_service_key(service)
            if key is not None:
                mdns_key_owners[key].add(device.id)
        if (
            device.sources == {DiscoverySource.MDNS}
            and not device.mac_addresses
            and not device.ble_addresses
            and not device.service_ids
        ):
            weak_mdns.append(device.id)
            issues.append({
                "severity": "warning",
                "code": "weak_mdns_only_device",
                "device_id": device.id,
                "detail": (
                    "Device has only mDNS evidence and no MAC, BLE, or service identity. "
                    "It is retained but cannot be strongly reconciled."
                ),
            })

    duplicate_mdns = 0
    for key, owners in sorted(mdns_key_owners.items()):
        if len(owners) <= 1:
            continue
        duplicate_mdns += 1
        issues.append({
            "severity": "error",
            "code": "duplicate_mdns_service_tuple",
            "device_ids": sorted(owners),
            "service_key": key,
            "detail": "Exact mDNS service tuple is attached to multiple device IDs.",
        })

    foreign_eui64 = 0
    for device in sorted(devices, key=lambda item: item.id):
        own_macs = {value.lower() for value in device.mac_addresses}
        for address in sorted(device.ip_addresses):
            decoded_mac = _eui64_mac_address(address)
            if decoded_mac is None or decoded_mac in own_macs:
                continue
            owners = set(mac_owners.get(decoded_mac, set()))
            owners.discard(device.id)
            if len(owners) != 1:
                continue
            foreign_eui64 += 1
            owner_id = next(iter(owners))
            issues.append({
                "severity": "error",
                "code": "foreign_eui64_address",
                "device_id": device.id,
                "address": address,
                "decoded_mac": decoded_mac,
                "owner_device_id": owner_id,
                "detail": "IPv6 modified-EUI-64 address decodes to a MAC owned by another device.",
            })

    error_count = sum(item["severity"] == "error" for item in issues)
    warning_count = sum(item["severity"] == "warning" for item in issues)
    return {
        "ok": error_count == 0,
        "device_count": len(devices),
        "error_count": error_count,
        "warning_count": warning_count,
        "summary": {
            "weak_mdns_only_devices": len(weak_mdns),
            "duplicate_mdns_service_tuples": duplicate_mdns,
            "foreign_eui64_addresses": foreign_eui64,
        },
        "issues": issues,
    }
