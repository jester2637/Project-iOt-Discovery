from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
import ipaddress
from typing import Any
from uuid import uuid4

from .classification import classify_device
from .models import DeviceRecord, DiscoverySource, Observation, ServiceObservation, utcnow
from .persistence import SQLiteStore



def _normalize_area(value: str | None) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) > 80:
        raise ValueError("Area must be 80 characters or fewer.")
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise ValueError("Area contains unsupported control characters.")
    return text


def _apply_classification(device: DeviceRecord) -> DeviceRecord:
    if device.vendor and device.vendor.strip().isdigit():
        device.vendor = None
    result = classify_device(device)
    device.category = result.category
    device.category_confidence = result.confidence
    device.category_evidence = list(result.evidence)
    return device


def _apply_override(device: DeviceRecord, override: dict[str, Any] | None) -> DeviceRecord:
    device.metadata.pop("override", None)
    device.area = None
    if not override:
        return device
    name = override.get("name")
    if name:
        device.metadata.setdefault("override", {})["name"] = str(name)
    category = override.get("category")
    if category:
        device.category = str(category)
        device.category_confidence = 1.0
        device.category_evidence = ["user_confirmed_override"]
    device_type = override.get("device_type")
    if device_type:
        device.device_type = str(device_type)
    area = _normalize_area(override.get("area"))
    if area:
        device.area = area
        device.metadata.setdefault("override", {})["area"] = area
    capabilities = override.get("capabilities") or set()
    device.capabilities.update(str(value) for value in capabilities)
    note = override.get("note")
    if note:
        device.metadata.setdefault("override", {})["note"] = str(note)
    return device

ACTIVE_NEIGHBOR_OWNERSHIP_STATES = {"REACHABLE", "DELAY", "PROBE", "PERMANENT"}


def _eui64_mac_address(value: str) -> str | None:
    """Decode a modified-EUI-64 IPv6 interface identifier back to its MAC."""
    try:
        address = ipaddress.IPv6Address(value)
    except ValueError:
        return None
    interface_id = address.packed[-8:]
    if interface_id[3:5] != b"\xff\xfe":
        return None
    mac = bytes(
        [
            interface_id[0] ^ 0x02,
            interface_id[1],
            interface_id[2],
            interface_id[5],
            interface_id[6],
            interface_id[7],
        ]
    )
    return ":".join(f"{byte:02x}" for byte in mac)


class AmbiguousIdentityError(ValueError):
    """Conflicting identity evidence must not create another device."""


class DeviceRegistry:
    """Device registry with conservative identity resolution and optional persistence."""

    def __init__(self, store: SQLiteStore | None = None) -> None:
        self._devices: dict[str, DeviceRecord] = {}
        self._strong_index: dict[str, set[str]] = defaultdict(set)
        self._ip_index: dict[str, set[str]] = defaultdict(set)
        self._mdns_index: dict[str, set[str]] = defaultdict(set)
        self._lock = asyncio.Lock()
        self._store = store
        self._overrides: dict[str, dict[str, Any]] = {}
        self._ambiguous_observations = 0

        if self._store is not None:
            self._overrides = {
                item["device_id"]: item
                for item in self._store.device_overrides()
                if item is not None
            }
            for device in self._store.load_devices():
                _apply_classification(device)
                _apply_override(device, self._overrides.get(device.id))
                self._devices[device.id] = device
                self._reindex(device)

    @staticmethod
    def _normalize(observation: Observation) -> Observation:
        data = observation.model_copy(deep=True)
        data.names = {value.strip() for value in data.names if value.strip()}
        data.ip_addresses = {value.strip() for value in data.ip_addresses if value.strip()}
        data.mac_addresses = {value.strip().lower() for value in data.mac_addresses if value.strip()}
        data.ble_addresses = {value.strip().lower() for value in data.ble_addresses if value.strip()}
        data.service_ids = {value.strip().lower() for value in data.service_ids if value.strip()}
        return data

    @staticmethod
    def _strong_keys(observation: Observation) -> set[str]:
        keys = {f"mac:{value}" for value in observation.mac_addresses}
        random_ble = observation.source == DiscoverySource.BLE and observation.metadata.get("address_type") == "random"
        if not random_ble:
            keys.update(f"ble:{value}" for value in observation.ble_addresses)
        keys.update(f"service:{value}" for value in observation.service_ids)
        return keys

    @staticmethod
    def _mdns_service_key(service: ServiceObservation) -> str | None:
        service_type = str(service.service_type or "").strip().lower()
        name = str(service.name or "").strip().rstrip(".").lower()
        host = str(service.host or "").strip().rstrip(".").lower()
        if not service_type.endswith(".local.") or not name or not host:
            return None
        return f"mdns:{service_type}|{name}|{host}"

    @classmethod
    def _mdns_continuity_keys(cls, observation: Observation) -> set[str]:
        if observation.source != DiscoverySource.MDNS:
            return set()
        return {
            key
            for service in observation.services
            if (key := cls._mdns_service_key(service)) is not None
        }

    def _mdns_continuity_match(self, observation: Observation) -> str | None:
        candidates: set[str] = set()
        for key in self._mdns_continuity_keys(observation):
            candidates.update(self._mdns_index.get(key, set()))
        if not candidates:
            return None
        strong = {
            device_id
            for device_id in candidates
            if self._device_has_strong_identity(self._devices[device_id])
        }
        if len(strong) == 1:
            return next(iter(strong))
        if len(strong) > 1:
            raise AmbiguousIdentityError("Multiple strong mDNS continuity candidates.")
        if len(candidates) == 1:
            return next(iter(candidates))
        raise AmbiguousIdentityError("Multiple weak mDNS continuity candidates.")

    @staticmethod
    def _authoritative_neighbor_claim(observation: Observation) -> bool:
        return (
            observation.source == DiscoverySource.NEIGHBOR
            and bool(observation.mac_addresses)
            and bool(observation.ip_addresses)
            and str(observation.metadata.get("state") or "").upper()
            in ACTIVE_NEIGHBOR_OWNERSHIP_STATES
        )

    def _reconcile_ip_ownership(
        self, owner_id: str, observation: Observation
    ) -> list[DeviceRecord]:
        """Retire stale current-IP aliases using active MAC-backed neighbor evidence."""
        if not self._authoritative_neighbor_claim(observation):
            return []
        changed: list[DeviceRecord] = []
        for ip in observation.ip_addresses:
            for other_id in list(self._ip_index.get(ip, set())):
                if other_id == owner_id:
                    continue
                other = self._devices.get(other_id)
                if other is None or ip not in other.ip_addresses:
                    continue
                other.ip_addresses.discard(ip)
                self._ip_index[ip].discard(other_id)
                if not self._ip_index[ip]:
                    del self._ip_index[ip]
                other.confidence = self._confidence(other)
                _apply_classification(other)
                _apply_override(other, self._overrides.get(other.id))
                changed.append(other.model_copy(deep=True))
        return changed

    @staticmethod
    def _device_has_strong_identity(device: DeviceRecord) -> bool:
        return bool(device.mac_addresses or device.ble_addresses or device.service_ids)

    def _prune_foreign_eui64_addresses(self, device: DeviceRecord) -> set[str]:
        """Remove only EUI-64 IPv6 addresses proven to belong to another MAC device."""
        removed: set[str] = set()
        own_macs = {value.lower() for value in device.mac_addresses}
        for address in list(device.ip_addresses):
            decoded_mac = _eui64_mac_address(address)
            if decoded_mac is None or decoded_mac in own_macs:
                continue
            owners = set(self._strong_index.get(f"mac:{decoded_mac}", set()))
            owners.discard(device.id)
            if len(owners) != 1:
                continue
            device.ip_addresses.discard(address)
            removed.add(address)
        return removed

    def _find_match(self, observation: Observation) -> str | None:
        observation_strong_keys = self._strong_keys(observation)
        strong_candidates: set[str] = set()
        for key in observation_strong_keys:
            strong_candidates.update(self._strong_index.get(key, set()))
        if len(strong_candidates) == 1:
            return next(iter(strong_candidates))
        if len(strong_candidates) > 1:
            raise AmbiguousIdentityError("Multiple strong identity candidates.")

        ip_candidates: set[str] = set()
        for ip in observation.ip_addresses:
            ip_candidates.update(self._ip_index.get(ip, set()))
        if len(ip_candidates) == 1:
            candidate_id = next(iter(ip_candidates))
            candidate = self._devices[candidate_id]
            # A previously unseen strong identity must not be folded into a
            # different strongly identified device just because DHCP reused its IP.
            # It may safely enrich a weak IP-only/mDNS-only record.
            if observation_strong_keys and self._device_has_strong_identity(candidate):
                return None
            return candidate_id
        if len(ip_candidates) > 1:
            # Strong evidence that matched no existing identity represents a new
            # physical claimant; authoritative neighbor reconciliation will retire
            # stale IP owners after the new record is created.
            if observation_strong_keys:
                return None
            continuity = self._mdns_continuity_match(observation)
            if continuity is not None:
                return continuity
            raise AmbiguousIdentityError("Multiple IP identity candidates.")

        # Exact mDNS service tuple continuity is weaker than MAC/service-ID/IP
        # evidence. Use it only when those stronger paths produced no owner.
        if not observation_strong_keys:
            continuity = self._mdns_continuity_match(observation)
            if continuity is not None:
                return continuity
        return None

    @staticmethod
    def _service_key(service: ServiceObservation) -> tuple[str, str | None, str | None, int | None]:
        return (service.service_type, service.name, service.host, service.port)

    def _merge(self, device: DeviceRecord, observation: Observation) -> DeviceRecord:
        device.last_seen = observation.observed_at
        device.names.update(observation.names)
        device.ip_addresses.update(observation.ip_addresses)
        device.mac_addresses.update(observation.mac_addresses)
        rotating_ble = observation.source == DiscoverySource.BLE and observation.metadata.get("address_type") == "random" and observation.service_ids
        if rotating_ble:
            device.ble_addresses = set(observation.ble_addresses)
        else:
            device.ble_addresses.update(observation.ble_addresses)
        device.service_ids.update(observation.service_ids)
        device.capabilities.update(observation.capabilities)
        device.sources.add(observation.source)

        if not device.vendor and observation.vendor:
            device.vendor = observation.vendor
        if not device.model and observation.model:
            device.model = observation.model
        if not device.device_type and observation.device_type:
            device.device_type = observation.device_type

        known_services = {self._service_key(item) for item in device.services}
        for service in observation.services:
            if self._service_key(service) not in known_services:
                device.services.append(service)
                known_services.add(self._service_key(service))

        if observation.metadata:
            source_key = observation.source.value
            previous = dict(device.metadata.get(source_key, {}))
            merged = dict(previous)
            merged.update(observation.metadata)
            if observation.source == DiscoverySource.SSDP:
                locations = set(previous.get("locations", []))
                location = observation.metadata.get("location")
                if location:
                    locations.add(str(location))
                if locations:
                    merged["locations"] = sorted(locations)
                service_locations = dict(previous.get("service_locations", {}))
                service_type = observation.metadata.get("st") or observation.metadata.get("nt")
                if service_type and location:
                    service_locations[str(service_type)] = str(location)
                if service_locations:
                    merged["service_locations"] = service_locations
            device.metadata[source_key] = merged
        return device

    @staticmethod
    def _confidence(device: DeviceRecord) -> float:
        if device.service_ids:
            return 0.95
        if device.mac_addresses or device.ble_addresses:
            return 0.90
        if device.ip_addresses and len(device.sources) >= 2:
            return 0.75
        if device.ip_addresses:
            return 0.60
        return 0.40

    def _reindex(self, device: DeviceRecord) -> None:
        for mac in device.mac_addresses:
            self._strong_index[f"mac:{mac}"].add(device.id)
        for address in device.ble_addresses:
            self._strong_index[f"ble:{address}"].add(device.id)
        for service_id in device.service_ids:
            self._strong_index[f"service:{service_id}"].add(device.id)
        for ip in device.ip_addresses:
            self._ip_index[ip].add(device.id)
        for service in device.services:
            key = self._mdns_service_key(service)
            if key is not None:
                self._mdns_index[key].add(device.id)

    def _rebuild_indexes(self) -> None:
        self._strong_index.clear()
        self._ip_index.clear()
        self._mdns_index.clear()
        for item in self._devices.values():
            self._reindex(item)

    async def ingest(self, observation: Observation) -> DeviceRecord:
        observation = self._normalize(observation)
        async with self._lock:
            try:
                device_id = self._find_match(observation)
            except AmbiguousIdentityError:
                self._ambiguous_observations += 1
                raise
            if device_id is None:
                device = DeviceRecord(id=str(uuid4()), created_at=utcnow(), last_seen=observation.observed_at)
                self._devices[device.id] = device
            else:
                device = self._devices[device_id]

            reconciled_devices = self._reconcile_ip_ownership(device.id, observation)
            previous_ble = set(device.ble_addresses)
            previous_ips = set(device.ip_addresses)
            self._merge(device, observation)
            self._prune_foreign_eui64_addresses(device)
            device.confidence = self._confidence(device)
            _apply_classification(device)
            _apply_override(device, self._overrides.get(device.id))
            # All identity sets grow except rotating BLE addresses.
            for address in previous_ble - device.ble_addresses:
                key = f"ble:{address}"
                self._strong_index[key].discard(device.id)
                if not self._strong_index[key]:
                    del self._strong_index[key]
            for address in previous_ips - device.ip_addresses:
                self._ip_index[address].discard(device.id)
                if not self._ip_index[address]:
                    del self._ip_index[address]
            self._reindex(device)
            if self._store is not None:
                # Retain the lock until one atomic persistence transaction finishes,
                # even on cancellation.
                if reconciled_devices:
                    write = asyncio.create_task(asyncio.to_thread(
                        self._store.save_reconciled_ingest,
                        device.model_copy(deep=True),
                        observation,
                        reconciled_devices,
                    ))
                else:
                    write = asyncio.create_task(asyncio.to_thread(
                        self._store.save_ingest, device.model_copy(deep=True), observation
                    ))
                try:
                    await asyncio.shield(write)
                except asyncio.CancelledError:
                    await write
                    raise
            return device.model_copy(deep=True)

    async def ingest_many(self, observations: list[Observation]) -> list[DeviceRecord]:
        results: list[DeviceRecord] = []
        for observation in observations:
            try:
                results.append(await self.ingest(observation))
            except AmbiguousIdentityError:
                continue
        return results

    async def set_override(
        self,
        device_id: str,
        *,
        name: str | None = None,
        category: str | None = None,
        device_type: str | None = None,
        area: str | None = None,
        capabilities: set[str] | None = None,
        note: str | None = None,
    ) -> DeviceRecord:
        async with self._lock:
            device = self._devices.get(device_id)
            if device is None:
                raise KeyError(device_id)
            override = {
                "device_id": device_id,
                "name": name,
                "category": category,
                "device_type": device_type,
                "area": _normalize_area(area),
                "capabilities": set(capabilities or set()),
                "note": note,
            }
            self._overrides[device_id] = override
            _apply_classification(device)
            _apply_override(device, override)
            if self._store is not None:
                self._store.save_device_override(
                    device_id, name=name, category=category, device_type=device_type, area=override["area"],
                    capabilities=set(capabilities or set()), note=note,
                )
            return device.model_copy(deep=True)

    async def set_area(self, device_id: str, area: str | None) -> DeviceRecord:
        async with self._lock:
            device = self._devices.get(device_id)
            if device is None:
                raise KeyError(device_id)
            current = dict(self._overrides.get(device_id) or {"device_id": device_id})
            normalized = _normalize_area(area)
            current["area"] = normalized
            current.setdefault("name", None)
            current.setdefault("category", None)
            current.setdefault("device_type", None)
            current.setdefault("capabilities", set())
            current.setdefault("note", None)
            self._overrides[device_id] = current
            _apply_classification(device)
            _apply_override(device, current)
            if self._store is not None:
                self._store.save_device_override(
                    device_id, name=current.get("name"), category=current.get("category"),
                    device_type=current.get("device_type"), area=normalized,
                    capabilities=set(current.get("capabilities") or set()), note=current.get("note"),
                )
            return device.model_copy(deep=True)

    async def overrides(self) -> list[dict[str, Any]]:
        async with self._lock:
            return [dict(value) for value in self._overrides.values()]

    async def list_devices(self) -> list[DeviceRecord]:
        async with self._lock:
            devices = [device.model_copy(deep=True) for device in self._devices.values()]
        return sorted(devices, key=lambda item: item.display_name.lower())

    async def clear(self) -> None:
        async with self._lock:
            self._devices.clear()
            self._strong_index.clear()
            self._ip_index.clear()
            if self._store is not None:
                self._store.clear()

    async def stats(self) -> dict[str, int]:
        async with self._lock:
            devices = list(self._devices.values())
        stats = {
            "devices": len(devices),
            "ambiguous_observations": self._ambiguous_observations,
            "with_ip": sum(bool(item.ip_addresses) for item in devices),
            "with_mac": sum(bool(item.mac_addresses) for item in devices),
            "with_ble": sum(bool(item.ble_addresses) for item in devices),
            "multi_source": sum(len(item.sources) > 1 for item in devices),
        }
        if self._store is not None:
            stats["observations"] = await asyncio.to_thread(self._store.observation_count)
        return stats

    async def category_counts(self) -> dict[str, int]:
        async with self._lock:
            counts = Counter(item.category for item in self._devices.values())
        return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))

    async def history(self, *, device_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if self._store is None:
            return []
        async with self._lock:
            return self._store.history(device_id=device_id, limit=limit)
