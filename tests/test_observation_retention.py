from concurrent.futures import ThreadPoolExecutor
import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.models import DeviceRecord, Observation, DiscoverySource
from iot_discovery import observation_retention as retention_module
from iot_discovery.observation_retention import (
    RetentionPolicy,
    cleanup_runs_required,
    daily_summaries,
    prune_batch,
    record_cleanup_error,
    retention_backlog,
    retention_loop,
    run_retention,
    storage_status,
)
from iot_discovery.persistence import SQLiteStore

NOW = datetime(2026, 9, 28, 12, tzinfo=timezone.utc)


def add(store, when, device_id="d1", source=DiscoverySource.KASA):
    device = DeviceRecord(id=device_id, names={"Preserved device"})
    store.save_ingest(device, Observation(source=source, observed_at=when))


def test_cutoff_batch_and_retry_preserve_exact_counts(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    for _ in range(5):
        add(store, NOW - timedelta(days=31))
    add(store, NOW - timedelta(days=30))
    add(store, NOW)
    policy = RetentionPolicy(batch_size=2)
    assert prune_batch(store, policy, now=NOW)["observations_pruned"] == 2
    assert store.observation_count() == 5
    assert prune_batch(store, policy, now=NOW)["observations_pruned"] == 2
    assert prune_batch(store, policy, now=NOW)["observations_pruned"] == 1
    assert prune_batch(store, policy, now=NOW)["observations_pruned"] == 0
    assert store.observation_count() == 2
    assert daily_summaries(store)[0]["observation_count"] == 5
    assert storage_status(store, policy)["observations_pruned_total"] == 5


def test_cleanup_preserves_registry_overrides_state_and_audit(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    add(store, NOW - timedelta(days=90))
    store.save_device_override("d1", name="Named", area="Office")
    store.save_live_state_fields("d1", "kasa-local", {"power.on": False},
        observed_at=NOW.isoformat(), stale_after_seconds=300, replace_source=True)
    store.save_control_audit(device_id="d1", adapter_id="kasa-local", operation="power.set", outcome="denied")
    with closing(store._connect()) as connection:
        tables = ["devices", "identity_keys", "device_overrides", "live_state_fields", "control_audit"]
        before = {name: [tuple(row) for row in connection.execute(f"SELECT * FROM {name}")] for name in tables}
    prune_batch(store, RetentionPolicy(), now=NOW)
    with closing(store._connect()) as connection:
        after = {name: [tuple(row) for row in connection.execute(f"SELECT * FROM {name}")] for name in tables}
    assert before == after
    assert store.observation_count() == 0


def test_summary_and_delete_roll_back_together(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    add(store, NOW - timedelta(days=31))
    with closing(store._connect()) as connection, connection:
        connection.execute("CREATE TRIGGER fail_delete BEFORE DELETE ON observations BEGIN SELECT RAISE(ABORT, 'test interruption'); END")
    with pytest.raises(Exception, match="test interruption"):
        prune_batch(store, RetentionPolicy(), now=NOW)
    assert store.observation_count() == 1
    assert daily_summaries(store) == []
    assert storage_status(store, RetentionPolicy())["observations_pruned_total"] == 0
    with closing(store._connect()) as connection, connection:
        connection.execute("DROP TRIGGER fail_delete")
    prune_batch(store, RetentionPolicy(), now=NOW)
    assert daily_summaries(store)[0]["observation_count"] == 1


def test_concurrent_cleanup_does_not_double_count(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    for _ in range(8):
        add(store, NOW - timedelta(days=31))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: prune_batch(store, RetentionPolicy(batch_size=4), now=NOW), range(2)))
    assert sum(row["observations_pruned"] for row in results) == 8
    assert daily_summaries(store)[0]["observation_count"] == 8


def test_utc_day_grouping_and_summary_expiry(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    add(store, datetime(2026, 8, 1, 1, tzinfo=timezone(timedelta(hours=2))))
    add(store, datetime(2026, 7, 31, 23, 30, tzinfo=timezone.utc))
    add(store, NOW - timedelta(days=400))
    prune_batch(store, RetentionPolicy(), now=NOW)
    summary = daily_summaries(store)[0]
    assert summary["day"] == "2026-07-31"
    assert summary["observation_count"] == 2
    assert summary["first_seen"] == "2026-07-31T23:00:00+00:00"
    assert len(daily_summaries(store)) == 1
    prune_batch(store, RetentionPolicy(), now=NOW + timedelta(days=400))
    assert daily_summaries(store) == []


def test_disabled_policy_makes_no_changes(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    add(store, NOW - timedelta(days=60))
    assert prune_batch(store, RetentionPolicy(enabled=False), now=NOW)["observations_pruned"] == 0
    assert store.observation_count() == 1
    assert daily_summaries(store) == []


def test_summaries_are_separated_by_device_and_source(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    for device in ("d1", "d2"):
        for source in (DiscoverySource.KASA, DiscoverySource.MDNS):
            add(store, NOW - timedelta(days=40), device, source)
    prune_batch(store, RetentionPolicy(), now=NOW)
    assert len(daily_summaries(store)) == 4
    assert len(daily_summaries(store, device_id="d1")) == 2
    assert len(daily_summaries(store, limit=1)) == 1
    store.clear()
    assert daily_summaries(store) == []


def test_cleanup_uses_index_and_history_has_matching_index(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    with closing(store._connect()) as connection:
        plans = connection.execute("EXPLAIN QUERY PLAN SELECT id FROM observations WHERE julianday(observed_at)<julianday(?) ORDER BY julianday(observed_at), id LIMIT 1000", (NOW.isoformat(),)).fetchall()
        assert any("idx_observations_retention_time" in row[3] for row in plans)
        plans = connection.execute(
            "EXPLAIN QUERY PLAN SELECT count(*) FROM observations "
            "WHERE julianday(observed_at)<julianday(?)",
            (NOW.isoformat(),),
        ).fetchall()
        assert any("idx_observations_retention_time" in row[3] for row in plans)
        plans = connection.execute("EXPLAIN QUERY PLAN SELECT * FROM observations WHERE device_id=? ORDER BY id DESC LIMIT 100", ("d1",)).fetchall()
        assert any("idx_observations_device_id" in row[3] for row in plans)
        assert not any("TEMP B-TREE" in row[3] for row in plans)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"raw_days": 0},
        {"raw_days": 31, "summary_days": 30},
        {"batch_size": 10001},
        {"batches_per_run": 0},
        {"interval_seconds": 0},
        {"catchup_interval_seconds": 1},
        {"interval_seconds": 60, "catchup_interval_seconds": 61},
    ],
)
def test_invalid_policy_rejected(kwargs):
    with pytest.raises(ValueError):
        RetentionPolicy(**kwargs)


def test_read_only_storage_routes_and_dashboard(tmp_path, monkeypatch):
    store = SQLiteStore(tmp_path / "test.db")
    monkeypatch.setattr(app_module, "STORE", store)
    with TestClient(app_module.app) as client:
        info = client.get("/storage").json()
        assert info["raw_retention_days"] == 30
        assert info["database_bytes"] > 0
        assert info["disk_free_bytes"] > 0
        assert client.get("/observation-summaries").json() == []
        assert client.post("/storage").status_code == 405
        assert client.get("/observation-summaries?limit=1001").status_code == 422
        assert "storageSummary" in client.get("/").text


def test_migration_is_additive_and_idempotent(tmp_path):
    path = tmp_path / "test.db"
    store = SQLiteStore(path)
    add(store, NOW)
    with closing(store._connect()) as connection, connection:
        connection.execute("DROP TABLE observation_daily_summaries")
        connection.execute("UPDATE schema_meta SET value='5' WHERE key='schema_version'")
    migrated = SQLiteStore(path)
    assert migrated.observation_count() == 1
    assert len(migrated.load_devices()) == 1
    assert daily_summaries(migrated) == []
    assert SQLiteStore(path).observation_count() == 1


def test_per_run_budget_limits_cleanup(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    for _ in range(7):
        add(store, datetime.now(timezone.utc) - timedelta(days=40))
    result = asyncio.run(run_retention(store, RetentionPolicy(batch_size=2, batches_per_run=2)))
    assert result["observations_pruned"] == 4
    assert store.observation_count() == 3


def test_failure_visible_until_successful_retry(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    record_cleanup_error(store, "OperationalError")
    assert storage_status(store, RetentionPolicy())["last_cleanup_error"] == "OperationalError"
    prune_batch(store, RetentionPolicy(), now=NOW)
    assert storage_status(store, RetentionPolicy())["last_cleanup_error"] is None


def test_policy_reads_cleanup_budget_and_catchup_env(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_OBSERVATION_RETENTION_BATCH_SIZE", "2500")
    monkeypatch.setenv("IOT_DISCOVERY_OBSERVATION_RETENTION_BATCHES_PER_RUN", "8")
    monkeypatch.setenv("IOT_DISCOVERY_OBSERVATION_RETENTION_INTERVAL_SECONDS", "1800")
    monkeypatch.setenv(
        "IOT_DISCOVERY_OBSERVATION_RETENTION_CATCHUP_INTERVAL_SECONDS",
        "45",
    )

    policy = RetentionPolicy.from_env()

    assert policy.batch_size == 2500
    assert policy.batches_per_run == 8
    assert policy.interval_seconds == 1800
    assert policy.catchup_interval_seconds == 45


def test_million_row_backlog_estimate_uses_bounded_run_budget():
    policy = RetentionPolicy()

    assert policy.batch_size * policy.batches_per_run == 20_000
    assert cleanup_runs_required(1_000_000, 0, policy) == 50
    assert cleanup_runs_required(0, 1_000_000, policy) == 50
    assert cleanup_runs_required(1_000_000, 1, policy) == 50


def test_backlog_telemetry_tracks_remaining_cleanup_runs(tmp_path):
    store = SQLiteStore(tmp_path / "test.db")
    for _ in range(7):
        add(store, NOW - timedelta(days=40))

    policy = RetentionPolicy(batch_size=2, batches_per_run=2)
    before = retention_backlog(store, policy, now=NOW)

    assert before["expired_observations"] == 7
    assert before["cleanup_capacity_per_run"] == 4
    assert before["estimated_cleanup_runs"] == 2
    assert before["catchup_required"] is True

    result = asyncio.run(run_retention(store, policy))
    assert result["observations_pruned"] == 4

    after = retention_backlog(store, policy, now=NOW)
    assert after["expired_observations"] == 3
    assert after["estimated_cleanup_runs"] == 1
    assert after["catchup_required"] is True

    status = storage_status(store, policy)
    assert status["cleanup_capacity_per_run"] == 4
    assert status["catchup_interval_seconds"] == 30
    assert status["database_used_bytes"] <= status["database_bytes"]


def test_retention_loop_uses_short_catchup_delay_when_backlog_remains(
    tmp_path,
    monkeypatch,
):
    store = SQLiteStore(tmp_path / "test.db")
    policy = RetentionPolicy(catchup_interval_seconds=30)
    sleeps = []
    published = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError

    async def fake_run_retention(_store, _policy):
        return {"observations_pruned": 20_000, "summaries_pruned": 0}

    def fake_backlog(_store, _policy):
        return {
            "expired_observations": 100_000,
            "expired_summary_rows": 0,
            "cleanup_capacity_per_run": 20_000,
            "estimated_cleanup_runs": 5,
            "catchup_required": True,
        }

    async def fake_publish(event_type, payload):
        published.append((event_type, payload))

    monkeypatch.setattr(retention_module.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(retention_module, "run_retention", fake_run_retention)
    monkeypatch.setattr(retention_module, "retention_backlog", fake_backlog)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(retention_loop(store, policy, fake_publish))

    assert sleeps == [60, 30]
    assert published[0][0] == "storage.retention_completed"
    assert published[0][1]["catchup_required"] is True
    assert published[0][1]["next_run_seconds"] == 30
