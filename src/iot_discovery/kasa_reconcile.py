from __future__ import annotations

from typing import Any

from .kasa_runtime import (
    KasaCredentialsNotConfigured,
    KasaReadFailure,
    KasaState,
    current_kasa_credential_status,
    read_kasa_state,
)
from .live_state import LiveStateStore, kasa_state_values
from .models import DeviceRecord, DiscoverySource, Observation, utcnow
from .registry import DeviceRegistry


def _safe_failure(exc: Exception) -> dict[str, str]:
    if isinstance(exc, KasaReadFailure):
        payload = {"category": exc.category, "reason": exc.reason}
        if exc.stage:
            payload['stage'] = exc.stage
        if exc.code:
            payload["code"] = exc.code
        return payload
    if isinstance(exc, KasaCredentialsNotConfigured):
        return {"category": "credentials", "reason": "credentials_not_configured"}
    if isinstance(exc, ValueError):
        return {"category": "target", "reason": "invalid_target"}
    return {"category": "internal", "reason": type(exc).__name__}


def _metadata_observation(device: DeviceRecord, state: KasaState) -> Observation:
    alias = (state.alias or "").strip()
    capabilities = {"kasa.local", "power.switch"}
    if state.brightness is not None or "kasa.dimmer" in device.capabilities:
        capabilities.add("kasa.dimmer")
    return Observation(
        source=DiscoverySource.KASA,
        names=set(),
        ip_addresses=set(device.ip_addresses),
        mac_addresses=set(device.mac_addresses),
        vendor=device.vendor or "TP-Link Corporation Limited",
        model=state.model or device.model,
        device_type=device.device_type,
        capabilities=capabilities,
        metadata={
            "authenticated_alias": alias or None,
            "metadata_source": "authenticated_read",
            "metadata_reconciled_at": utcnow().isoformat(),
        },
    )


async def reconcile_kasa_metadata(
    registry: DeviceRegistry,
    *,
    timeout: float = 3.0,
    state_store: LiveStateStore | None = None,
    state_stale_after_seconds: float = 300.0,
) -> dict[str, Any]:
    status = current_kasa_credential_status()
    devices = [
        item for item in await registry.list_devices()
        if "kasa.local" in item.capabilities
    ]
    result: dict[str, Any] = {
        "configured": status.configured,
        "source": status.source,
        "eligible": len(devices),
        "attempted": 0,
        "updated": 0,
        "aliases": 0,
        "errors": {},
    }
    if not status.configured:
        return result

    for device in devices:
        result["attempted"] += 1
        try:
            state = await read_kasa_state(device, timeout=timeout)
            if state_store is not None:
                await state_store.update(
                    device.id,
                    "kasa-local",
                    kasa_state_values(state),
                    stale_after_seconds=state_stale_after_seconds,
                )
            observation = _metadata_observation(device, state)
            await registry.ingest(observation)
        except Exception as exc:
            result["errors"][device.id] = _safe_failure(exc)
            continue
        result["updated"] += 1
        if state.alias:
            result["aliases"] += 1

    return result
