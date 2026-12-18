"""Phase 2 authenticated read-only unified device inventory.

Only exact, unique 48-bit unicast MAC matches on both sides are confirmed.
HA's device/entity registry is inspected from narrowly allowlisted files,
never core.config_entries or pairing/credentials. No Home Assistant API calls,
no SQLite writes, no controls, no invented live-state claims.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping


_MAC = re.compile(r"^(?:[a-fA-F0-9]{2}[:-]){5}[a-fA-F0-9]{2}$|^[a-fA-F0-9]{12}$")
_UUID = re.compile(r"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_UUID_COMPACT = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
_MAC_COMPACT = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{12}(?![0-9a-f])")
_MAC_ANY = re.compile(r"(?i)(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}")
_IPV4 = re.compile(r"(?<![0-9])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9])")
MAX_REGISTRY_BYTES = 8 * 1024 * 1024
POLICY = "exact_unique_unicast_mac_both_registries"


def _mac(value: object) -> str | None:
    if not isinstance(value, str) or not _MAC.fullmatch(value.strip()):
        return None
    normalized = re.sub(r"[:-]", "", value.strip()).lower()
    raw = bytes.fromhex(normalized)
    if not any(raw) or all(b == 0xff for b in raw) or raw[0] & 1:
        return None
    return normalized


def _clean_label(value: object) -> str:
    if not isinstance(value, str):
        return ""
    # No raw HTML, URL, hostname, token, MAC, or control codes in browser text.
    label = "".join(c for c in value.strip() if c.isprintable())
    if ("://" in label or _MAC.fullmatch(label) or _UUID.search(label)
            or _UUID_COMPACT.search(label) or _MAC_COMPACT.search(label)
            or _MAC_ANY.search(label) or _IPV4.search(label)):
        return ""
    return label[:96]


def _ha_registry(storage: Path, name: str, collection: str) -> list[dict[str, Any]]:
    # Do not resolve arbitrary names; call only with literal allowlisted names.
    if name not in {"core.device_registry", "core.entity_registry"}:
        raise ValueError("HA registry file is not allowlisted")
    path = storage / name
    if path.is_symlink() or not path.is_file():
        raise ValueError("HA registry unavailable")
    if path.stat().st_size > MAX_REGISTRY_BYTES:
        raise ValueError("HA registry exceeds size limit")
    # Data is read once; no HA token or HA API call is required.
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("data", {}).get(collection)
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError("HA registry schema is unexpected")
    return rows


def read_ha_registries(storage: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read only HA's two noncredential registries."""
    return (
        _ha_registry(storage, "core.device_registry", "devices"),
        _ha_registry(storage, "core.entity_registry", "entities"),
    )


def build_unified_inventory(
    project: list[Mapping[str, Any]],
    ha_devices: list[dict[str, Any]],
    ha_entities: list[dict[str, Any]],
) -> dict[str, Any]:
    project_by_id: dict[str, Mapping[str, Any]] = {}
    project_macs: dict[str, set[str]] = {}
    project_for_mac: dict[str, set[str]] = defaultdict(set)

    for p in project:
        pid = p.get("id")
        if not isinstance(pid, str) or not pid or pid in project_by_id:
            raise ValueError("Project IoT registry has invalid/duplicate device IDs")
        project_by_id[pid] = p
        macs = {_mac(x) for x in (p.get("mac_addresses") or [])}
        project_macs[pid] = {x for x in macs if x}
        for mac in project_macs[pid]:
            project_for_mac[mac].add(pid)

    ha_by_id: dict[str, dict[str, Any]] = {}
    ha_macs: dict[str, set[str]] = {}
    for h in ha_devices:
        hid = h.get("id")
        if not isinstance(hid, str) or not hid or hid in ha_by_id:
            raise ValueError("Home Assistant registry has invalid/duplicate device IDs")
        ha_by_id[hid] = h
        ha_macs[hid] = set()
        for conn in h.get("connections") or []:
            if isinstance(conn, (list, tuple)) and len(conn) == 2 and conn[0] == "mac":
                mac = _mac(conn[1])
                if mac:
                    ha_macs[hid].add(mac)

    possible: dict[str, set[str]] = {
        hid: set().union(*(project_for_mac.get(mac, set()) for mac in macs))
        for hid, macs in ha_macs.items()
    }
    ha_for_project: dict[str, set[str]] = defaultdict(set)
    for hid, pids in possible.items():
        for pid in pids:
            ha_for_project[pid].add(hid)

    entities_by_ha: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in ha_entities:
        hid = e.get("device_id")
        if isinstance(hid, str) and hid in ha_by_id:
            entities_by_ha[hid].append(e)

    confirmed = []
    ambiguous = 0
    unmatched = 0
    without_mac = 0
    for hid in sorted(ha_by_id):
        macs = ha_macs[hid]
        pids = possible[hid]
        if not macs:
            without_mac += 1
            continue
        if not pids:
            unmatched += 1
            continue
        if len(pids) != 1 or len(ha_for_project[next(iter(pids))]) != 1:
            ambiguous += 1
            continue
        pid = next(iter(pids))
        record = project_by_id[pid]
        h = ha_by_id[hid]
        entities = [
            e for e in entities_by_ha[hid]
            if not e.get("disabled_by") and not e.get("hidden_by")
        ]
        platforms = sorted({
            str(e["platform"]) for e in entities if isinstance(e.get("platform"), str)
        })
        # Names are display-only and are never used as identity evidence.
        meta = record.get("metadata") or {}
        kasa = meta.get("kasa") if isinstance(meta, dict) else None
        alias = kasa.get("authenticated_alias") if isinstance(kasa, dict) else None
        project_name = _clean_label(alias) or _clean_label(next(iter(sorted(record.get("names") or [])), ""))
        ha_name = _clean_label(h.get("name_by_user")) or _clean_label(h.get("name"))
        label = project_name or ha_name or "Unnamed device"
        area = _clean_label(record.get("area"))
        confirmed.append({
            "name": label,
            "home_assistant_name": ha_name or label,
            "area": area,
            "manufacturer": _clean_label(h.get("manufacturer")),
            "model": _clean_label(record.get("model") or h.get("model")),
            "platforms": platforms,
            "enabled_entity_count": len(entities),
            "has_enabled_entities": bool(entities),
            "match": "confirmed_unique_mac",
            "status": "registered_not_live_checked",
        })

    # Deterministic list ordering; never send raw MAC, stable UUID, or other
    # device-identifying values to the browser.
    confirmed.sort(key=lambda x: (x["area"].casefold(), x["name"].casefold(),
                                  x["home_assistant_name"].casefold()))
    return {
        "read_only": True,
        "matching_policy": POLICY,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "counts": {
            "project_devices": len(project_by_id),
            "ha_devices": len(ha_by_id),
            "ha_entities": len(ha_entities),
            "confirmed": len(confirmed),
            "confirmed_with_enabled_entities": sum(d["has_enabled_entities"] for d in confirmed),
            "ambiguous": ambiguous,
            "ha_mac_unmatched": unmatched,
            "ha_without_mac": without_mac,
        },
        "devices": confirmed,
        "limitations": [
            "Home Assistant entity registration is not live device availability.",
            "SmartThings alias/model review candidates are not identity matches.",
            "This view cannot operate physical devices.",
        ],
    }


def configured_storage() -> Path:
    value = os.getenv("IOT_DISCOVERY_HA_STORAGE_DIR", "").strip()
    if not value:
        raise ValueError("Home Assistant registry integration is not configured")
    path = Path(value)
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Home Assistant registry directory is unavailable")
    return path


def enabled() -> bool:
    return os.getenv("IOT_DISCOVERY_UNIFIED_INVENTORY_ENABLED", "0") == "1"
