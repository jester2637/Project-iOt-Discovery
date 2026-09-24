from __future__ import annotations

import hashlib

from bleak import BleakScanner

from ..models import DiscoverySource, Observation, ServiceObservation

PLACEHOLDER_NAMES = {"0102000000", "unknown", "none"}


def _meaningful_names(names: set[str]) -> set[str]:
    return {
        value.strip()
        for value in names
        if value.strip() and value.strip().lower() not in PLACEHOLDER_NAMES
    }


def _random_identity_key(
    names: set[str], manufacturer_ids: list[str], service_uuids: list[str],
) -> str | None:
    useful_names = _meaningful_names(names)
    if not useful_names:
        return None
    material = "|".join(
        [
            ",".join(sorted(value.lower() for value in useful_names)),
            ",".join(sorted(manufacturer_ids)),
            ",".join(sorted(value.lower() for value in service_uuids)),
        ]
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
    return f"ble-fingerprint:{digest}"


async def scan(timeout: float = 5.0) -> list[Observation]:
    discovered = await BleakScanner.discover(timeout=timeout, return_adv=True)
    observations: list[Observation] = []

    for device, advertisement in discovered.values():
        names: set[str] = set()
        if device.name:
            names.add(device.name)
        if advertisement.local_name:
            names.add(advertisement.local_name)

        service_uuids = list(advertisement.service_uuids)
        services = [
            ServiceObservation(service_type=f"ble:{uuid}")
            for uuid in service_uuids
        ]
        manufacturer_ids = sorted(str(value) for value in advertisement.manufacturer_data)
        details = getattr(device, "details", None) or {}
        props = details.get("props", {}) if isinstance(details, dict) else {}
        address_type = str(props.get("AddressType", "unknown")).lower()

        service_ids: set[str] = set()
        ephemeral = False
        if address_type == "random":
            fingerprint = _random_identity_key(names, manufacturer_ids, service_uuids)
            if fingerprint:
                service_ids.add(fingerprint)
            else:
                ephemeral = True

        metadata = {
            "rssi": advertisement.rssi,
            "manufacturer_ids": manufacturer_ids,
            "service_uuids": service_uuids,
            "address_type": address_type,
            "ephemeral": ephemeral,
        }
        observations.append(
            Observation(
                source=DiscoverySource.BLE,
                names=names,
                ble_addresses={device.address},
                service_ids=service_ids,
                services=services,
                metadata=metadata,
            )
        )

    return observations
