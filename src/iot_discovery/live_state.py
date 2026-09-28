from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from .persistence import SQLiteStore


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class LiveStateField(BaseModel):
    value: Any
    source: str
    observed_at: datetime
    stale_after_seconds: float
    age_seconds: float
    fresh: bool


class DeviceLiveState(BaseModel):
    device_id: str
    available: bool = False
    updated_at: datetime | None = None
    fields: dict[str, LiveStateField] = Field(default_factory=dict)
    fresh_fields: int = 0
    stale_fields: int = 0


@dataclass(slots=True)
class _StoredField:
    value: Any
    source: str
    observed_at: datetime
    stale_after_seconds: float


class LiveStateStore:
    """Normalized last-known device state with optional SQLite persistence."""

    def __init__(self, store: "SQLiteStore | None" = None) -> None:
        self._devices: dict[str, dict[str, _StoredField]] = {}
        self._lock = asyncio.Lock()
        self._store = store
        self._change_callback: Callable[[DeviceLiveState, list[str], str], Awaitable[None]] | None = None
        if store is not None:
            for row in store.load_live_state_fields():
                observed_at = datetime.fromisoformat(str(row["observed_at"]))
                if observed_at.tzinfo is None:
                    observed_at = observed_at.replace(tzinfo=timezone.utc)
                self._devices.setdefault(str(row["device_id"]), {})[str(row["state_key"])] = _StoredField(
                    value=row["value"],
                    source=str(row["source"]),
                    observed_at=observed_at,
                    stale_after_seconds=float(row["stale_after_seconds"]),
                )

    def set_change_callback(
        self,
        callback: Callable[[DeviceLiveState, list[str], str], Awaitable[None]] | None,
    ) -> None:
        self._change_callback = callback

    @staticmethod
    def _snapshot(
        device_id: str,
        fields: dict[str, _StoredField],
        *,
        now: datetime | None = None,
    ) -> DeviceLiveState:
        if not fields:
            return DeviceLiveState(device_id=device_id)
        current = now or utcnow()
        rendered: dict[str, LiveStateField] = {}
        fresh_fields = 0
        for key, item in sorted(fields.items()):
            age = max(0.0, (current - item.observed_at).total_seconds())
            fresh = age <= item.stale_after_seconds
            fresh_fields += int(fresh)
            rendered[key] = LiveStateField(
                value=item.value,
                source=item.source,
                observed_at=item.observed_at,
                stale_after_seconds=item.stale_after_seconds,
                age_seconds=round(age, 3),
                fresh=fresh,
            )
        updated_at = max(item.observed_at for item in fields.values())
        return DeviceLiveState(
            device_id=device_id,
            available=True,
            updated_at=updated_at,
            fields=rendered,
            fresh_fields=fresh_fields,
            stale_fields=len(rendered) - fresh_fields,
        )

    async def update(
        self,
        device_id: str,
        source: str,
        values: dict[str, Any],
        *,
        stale_after_seconds: float,
        observed_at: datetime | None = None,
        replace_source: bool = True,
    ) -> DeviceLiveState:
        if stale_after_seconds <= 0:
            raise ValueError("stale_after_seconds must be greater than zero")
        observed = observed_at or utcnow()
        cleaned = {str(key): value for key, value in values.items() if value is not None}
        changed_fields: list[str] = []
        async with self._lock:
            fields = self._devices.setdefault(device_id, {})
            before = dict(fields)
            if self._store is not None:
                self._store.save_live_state_fields(
                    device_id, source, cleaned,
                    observed_at=observed.isoformat(),
                    stale_after_seconds=float(stale_after_seconds),
                    replace_source=replace_source,
                )
            if replace_source:
                for key in list(fields):
                    if fields[key].source == source and key not in cleaned:
                        del fields[key]
            for key, value in cleaned.items():
                fields[key] = _StoredField(
                    value=value, source=source, observed_at=observed,
                    stale_after_seconds=float(stale_after_seconds),
                )
            if not fields:
                self._devices.pop(device_id, None)
                snapshot = DeviceLiveState(device_id=device_id)
            else:
                snapshot = self._snapshot(device_id, dict(fields), now=observed)
            after = dict(fields)
            changed_fields = sorted(
                key for key in set(before) | set(after)
                if (
                    before.get(key) is None
                    or after.get(key) is None
                    or before[key].value != after[key].value
                    or before[key].source != after[key].source
                )
            )
            callback = self._change_callback
        if callback is not None and changed_fields:
            await callback(snapshot, changed_fields, source)
        return snapshot

    async def get(self, device_id: str) -> DeviceLiveState:
        async with self._lock:
            fields = dict(self._devices.get(device_id, {}))
        return self._snapshot(device_id, fields)

    async def list(self, *, fresh_only: bool = False) -> list[DeviceLiveState]:
        async with self._lock:
            copied = {device_id: dict(fields) for device_id, fields in self._devices.items()}
        snapshots = [self._snapshot(device_id, fields) for device_id, fields in copied.items()]
        if fresh_only:
            snapshots = [item for item in snapshots if item.fresh_fields > 0]
        return sorted(snapshots, key=lambda item: item.device_id)

    async def stats(self) -> dict[str, int]:
        snapshots = await self.list()
        return {
            "devices": len(snapshots),
            "fields": sum(len(item.fields) for item in snapshots),
            "fresh_fields": sum(item.fresh_fields for item in snapshots),
            "stale_fields": sum(item.stale_fields for item in snapshots),
        }

    async def clear(self) -> None:
        async with self._lock:
            if self._store is not None:
                self._store.clear_live_state()
            self._devices.clear()


def kasa_state_values(state: Any) -> dict[str, Any]:
    values: dict[str, Any] = {"power.on": bool(state.is_on)}
    brightness = getattr(state, "brightness", None)
    if isinstance(brightness, (int, float)) and not isinstance(brightness, bool):
        values["light.brightness"] = int(brightness)
    return values


def samsung_tv_state_values(state: Any) -> dict[str, Any]:
    values: dict[str, Any] = {}
    power_on = getattr(state, "power_on", None)
    if isinstance(power_on, bool):
        values["power.on"] = power_on
    return values


def lg_webos_state_values(state: Any) -> dict[str, Any]:
    values: dict[str, Any] = {}
    volume = getattr(state, "volume", None)
    muted = getattr(state, "muted", None)
    power_on = getattr(state, "power_on", None)
    current_app_id = getattr(state, "current_app_id", None)
    if isinstance(volume, int) and not isinstance(volume, bool):
        values["media.volume"] = volume
    if isinstance(muted, bool):
        values["media.muted"] = muted
    if isinstance(power_on, bool):
        values["power.on"] = power_on
    if current_app_id:
        values["media.current_app_id"] = str(current_app_id)
    return values


def upnp_av_state_values(state: Any) -> dict[str, Any]:
    values: dict[str, Any] = {}
    volume = getattr(state, "volume", None)
    muted = getattr(state, "muted", None)
    transport_state = getattr(state, "transport_state", None)
    transport_status = getattr(state, "transport_status", None)
    transport_speed = getattr(state, "transport_speed", None)
    if isinstance(volume, int) and not isinstance(volume, bool):
        values["media.volume"] = volume
    if isinstance(muted, bool):
        values["media.muted"] = muted
    if transport_state:
        values["media.transport_state"] = str(transport_state)
    if transport_status:
        values["media.transport_status"] = str(transport_status)
    if transport_speed:
        values["media.transport_speed"] = str(transport_speed)
    return values
