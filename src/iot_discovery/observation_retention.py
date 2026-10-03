"""Bound discovery history without touching current device state or control audit."""
from __future__ import annotations

import asyncio
import os
import shutil
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import ceil
from typing import Any

from .models import utcnow
from .persistence import SQLiteStore


@dataclass(frozen=True)
class RetentionPolicy:
    enabled: bool = True
    raw_days: int = 30
    summary_days: int = 365
    batch_size: int = 1000
    batches_per_run: int = 20
    interval_seconds: int = 3600
    catchup_interval_seconds: int = 30

    def __post_init__(self) -> None:
        if not 1 <= self.raw_days <= self.summary_days <= 3650:
            raise ValueError("Retention requires 1 <= raw days <= summary days <= 3650")
        if not 1 <= self.batch_size <= 10000:
            raise ValueError("Retention batch size must be between 1 and 10000")
        if not 1 <= self.batches_per_run <= 100:
            raise ValueError("Retention batches per run must be between 1 and 100")
        if self.interval_seconds < 60:
            raise ValueError("Retention interval must be at least 60 seconds")
        if not 5 <= self.catchup_interval_seconds <= self.interval_seconds:
            raise ValueError(
                "Retention catch-up interval must be between 5 seconds and the normal interval"
            )

    @classmethod
    def from_env(cls) -> RetentionPolicy:
        enabled = os.environ.get("IOT_DISCOVERY_OBSERVATION_RETENTION_ENABLED", "1")
        if enabled not in {"0", "1"}:
            raise ValueError("Observation retention enabled must be 0 or 1")
        return cls(
            enabled=enabled == "1",
            raw_days=int(os.environ.get("IOT_DISCOVERY_OBSERVATION_RETENTION_DAYS", "30")),
            summary_days=int(os.environ.get("IOT_DISCOVERY_OBSERVATION_SUMMARY_DAYS", "365")),
            batch_size=int(
                os.environ.get("IOT_DISCOVERY_OBSERVATION_RETENTION_BATCH_SIZE", "1000")
            ),
            batches_per_run=int(
                os.environ.get("IOT_DISCOVERY_OBSERVATION_RETENTION_BATCHES_PER_RUN", "20")
            ),
            interval_seconds=int(
                os.environ.get("IOT_DISCOVERY_OBSERVATION_RETENTION_INTERVAL_SECONDS", "3600")
            ),
            catchup_interval_seconds=int(
                os.environ.get(
                    "IOT_DISCOVERY_OBSERVATION_RETENTION_CATCHUP_INTERVAL_SECONDS",
                    "30",
                )
            ),
        )


def _normalized_retention_clock(now: datetime | None) -> datetime:
    value = now or utcnow()
    if value.tzinfo is None:
        raise ValueError("Retention clock must be timezone aware")
    return value.astimezone(timezone.utc)


def _retention_cutoffs(
    policy: RetentionPolicy,
    now: datetime | None = None,
) -> tuple[datetime, str, str]:
    current = _normalized_retention_clock(now)
    raw_cutoff = (current - timedelta(days=policy.raw_days)).isoformat()
    summary_cutoff = (current - timedelta(days=policy.summary_days)).date().isoformat()
    return current, raw_cutoff, summary_cutoff


def cleanup_runs_required(
    expired_observations: int,
    expired_summary_rows: int,
    policy: RetentionPolicy,
) -> int:
    """Estimate bounded retention passes required at the configured per-run budget."""
    capacity = policy.batch_size * policy.batches_per_run
    observation_runs = ceil(max(0, int(expired_observations)) / capacity)
    summary_runs = ceil(max(0, int(expired_summary_rows)) / capacity)
    return max(observation_runs, summary_runs)


def retention_backlog(
    store: SQLiteStore,
    policy: RetentionPolicy,
    *,
    now: datetime | None = None,
) -> dict[str, int | bool]:
    _, raw_cutoff, summary_cutoff = _retention_cutoffs(policy, now)
    with closing(store._connect()) as connection:
        expired_observations = int(
            connection.execute(
                "SELECT count(*) FROM observations "
                "WHERE julianday(observed_at) < julianday(?)",
                (raw_cutoff,),
            ).fetchone()[0]
        )
        expired_summary_rows = int(
            connection.execute(
                "SELECT count(*) FROM observation_daily_summaries WHERE day < ?",
                (summary_cutoff,),
            ).fetchone()[0]
        )

    estimated_runs = cleanup_runs_required(
        expired_observations,
        expired_summary_rows,
        policy,
    )
    return {
        "expired_observations": expired_observations,
        "expired_summary_rows": expired_summary_rows,
        "cleanup_capacity_per_run": policy.batch_size * policy.batches_per_run,
        "estimated_cleanup_runs": estimated_runs,
        "catchup_required": bool(policy.enabled and estimated_runs > 0),
    }


def prune_batch(
    store: SQLiteStore,
    policy: RetentionPolicy,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    if not policy.enabled:
        return {"observations_pruned": 0, "summaries_pruned": 0}
    now, raw_cutoff, summary_cutoff = _retention_cutoffs(policy, now)
    # The writer lock covers summary insertion and raw deletion together. A crash
    # rolls both back; retries cannot count the same evidence twice.
    with closing(store._connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        rows = connection.execute(
            "SELECT id, device_id, source, observed_at FROM observations "
            "WHERE julianday(observed_at) < julianday(?) "
            "ORDER BY julianday(observed_at), id LIMIT ?",
            (raw_cutoff, policy.batch_size),
        ).fetchall()
        grouped: dict[tuple[str, str, str], list[datetime]] = {}
        for row in rows:
            observed = datetime.fromisoformat(row["observed_at"].replace("Z", "+00:00"))
            if observed.tzinfo is None:
                observed = observed.replace(tzinfo=timezone.utc)
            observed = observed.astimezone(timezone.utc)
            day = observed.date().isoformat()
            if day >= summary_cutoff:
                grouped.setdefault((day, row["device_id"], row["source"]), []).append(observed)
        for (day, device, source), dates in grouped.items():
            connection.execute(
                "INSERT INTO observation_daily_summaries VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(day, device_id, source) DO UPDATE SET "
                "observation_count=observation_count+excluded.observation_count, "
                "first_seen=min(first_seen, excluded.first_seen), "
                "last_seen=max(last_seen, excluded.last_seen)",
                (
                    day,
                    device,
                    source,
                    len(dates),
                    min(dates).isoformat(),
                    max(dates).isoformat(),
                ),
            )
        connection.executemany(
            "DELETE FROM observations WHERE id=?",
            [(row["id"],) for row in rows],
        )
        deleted = connection.execute(
            "DELETE FROM observation_daily_summaries WHERE rowid IN "
            "(SELECT rowid FROM observation_daily_summaries "
            "WHERE day < ? ORDER BY day LIMIT ?)",
            (summary_cutoff, policy.batch_size),
        ).rowcount
        connection.execute(
            "INSERT INTO schema_meta(key, value) VALUES('observations_pruned_total', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+excluded.value",
            (str(len(rows)),),
        )
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) "
            "VALUES('retention_last_success', ?)",
            (now.isoformat(),),
        )
        connection.execute("DELETE FROM schema_meta WHERE key='retention_last_error'")
    return {"observations_pruned": len(rows), "summaries_pruned": deleted}


def storage_status(store: SQLiteStore, policy: RetentionPolicy) -> dict[str, Any]:
    now = utcnow()
    backlog = retention_backlog(store, policy, now=now)
    with closing(store._connect()) as connection:
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        pages = connection.execute("PRAGMA page_count").fetchone()[0]
        free_pages = connection.execute("PRAGMA freelist_count").fetchone()[0]
        retained = connection.execute("SELECT count(*) FROM observations").fetchone()[0]
        summaries = connection.execute(
            "SELECT count(*), coalesce(sum(observation_count), 0) "
            "FROM observation_daily_summaries"
        ).fetchone()
        oldest = connection.execute(
            "SELECT observed_at FROM observations "
            "WHERE julianday(observed_at) IS NOT NULL "
            "ORDER BY julianday(observed_at), id LIMIT 1"
        ).fetchone()
        meta = dict(
            connection.execute(
                "SELECT key, value FROM schema_meta "
                "WHERE key IN ("
                "'observations_pruned_total', "
                "'retention_last_success', "
                "'retention_last_error'"
                ")"
            ).fetchall()
        )
    disk = shutil.disk_usage(store.path.parent)
    warnings = []
    if disk.free < max(1024**3, disk.total * 0.1):
        warnings.append("Low disk space: less than 10% or 1 GiB available.")
    if not policy.enabled:
        warnings.append("Automatic observation retention is disabled.")
    if meta.get("retention_last_error"):
        warnings.append("The last cleanup failed: " + meta["retention_last_error"])
    if backlog["catchup_required"]:
        warnings.append(
            "Retention backlog detected; bounded catch-up scheduling is active."
        )
    if oldest:
        oldest_time = datetime.fromisoformat(oldest[0].replace("Z", "+00:00"))
        if oldest_time.tzinfo is None:
            oldest_time = oldest_time.replace(tzinfo=timezone.utc)
        if oldest_time < now - timedelta(days=policy.raw_days + 1):
            warnings.append(
                "Expired observations remain; cleanup may be catching up or needs attention."
            )
    wal = store.path.with_name(store.path.name + "-wal")
    try:
        wal_bytes = wal.stat().st_size
    except FileNotFoundError:
        wal_bytes = 0

    database_bytes = pages * page_size
    reusable_bytes = free_pages * page_size
    return {
        "retention_enabled": policy.enabled,
        "raw_retention_days": policy.raw_days,
        "summary_retention_days": policy.summary_days,
        "batch_size": policy.batch_size,
        "max_batches_per_run": policy.batches_per_run,
        "cleanup_capacity_per_run": backlog["cleanup_capacity_per_run"],
        "interval_seconds": policy.interval_seconds,
        "catchup_interval_seconds": policy.catchup_interval_seconds,
        "retained_observations": retained,
        "expired_observations": backlog["expired_observations"],
        "daily_summary_rows": summaries[0],
        "expired_summary_rows": backlog["expired_summary_rows"],
        "summarized_observations": summaries[1],
        "estimated_cleanup_runs": backlog["estimated_cleanup_runs"],
        "catchup_required": backlog["catchup_required"],
        "observations_pruned_total": int(meta.get("observations_pruned_total", 0)),
        "oldest_observation_at": oldest[0] if oldest else None,
        "last_cleanup_at": meta.get("retention_last_success"),
        "last_cleanup_error": meta.get("retention_last_error"),
        "database_bytes": database_bytes,
        "database_used_bytes": max(0, database_bytes - reusable_bytes),
        "reusable_bytes": reusable_bytes,
        "wal_bytes": wal_bytes,
        "disk_free_bytes": disk.free,
        "warnings": warnings,
    }


def daily_summaries(
    store: SQLiteStore,
    *,
    device_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 1000))
    with closing(store._connect()) as connection:
        if device_id is None:
            rows = connection.execute(
                "SELECT * FROM observation_daily_summaries "
                "ORDER BY day DESC, device_id, source LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM observation_daily_summaries "
                "WHERE device_id=? ORDER BY day DESC, source LIMIT ?",
                (device_id, limit),
            ).fetchall()
    return [dict(row) for row in rows]


async def run_retention(store: SQLiteStore, policy: RetentionPolicy) -> dict[str, int]:
    total = {"observations_pruned": 0, "summaries_pruned": 0}
    if not policy.enabled:
        return total
    for _ in range(policy.batches_per_run):
        result = await asyncio.to_thread(prune_batch, store, policy)
        for key in total:
            total[key] += result[key]
        if max(result.values()) < policy.batch_size:
            break
        await asyncio.sleep(0.1)
    return total


def record_cleanup_error(store: SQLiteStore, error_type: str) -> None:
    with closing(store._connect()) as connection, connection:
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) "
            "VALUES('retention_last_error', ?)",
            (error_type,),
        )


async def retention_loop(
    store: SQLiteStore,
    policy: RetentionPolicy,
    publish: Any,
) -> None:
    if not policy.enabled:
        return
    await asyncio.sleep(60)
    while True:
        delay = policy.interval_seconds
        try:
            total = await run_retention(store, policy)
            backlog = await asyncio.to_thread(retention_backlog, store, policy)
            if backlog["catchup_required"]:
                delay = policy.catchup_interval_seconds
            await publish(
                "storage.retention_completed",
                {
                    **total,
                    **backlog,
                    "next_run_seconds": delay,
                },
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            try:
                await asyncio.to_thread(
                    record_cleanup_error,
                    store,
                    type(exc).__name__,
                )
            except Exception:
                pass  # A full/unwritable disk must not stop the retry loop.
            await publish(
                "storage.retention_failed",
                {
                    "error_type": type(exc).__name__,
                    "next_run_seconds": delay,
                },
            )
        await asyncio.sleep(delay)
