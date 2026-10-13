import importlib.util
import json
from pathlib import Path
import sqlite3

spec = importlib.util.spec_from_file_location(
    'cleanup_plan', Path(__file__).resolve().parents[1] / 'scripts/plan_duplicate_cleanup.py'
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def database():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE devices (id TEXT, created_at TEXT, record_json TEXT)')
    db.execute('CREATE TABLE observations (device_id TEXT)')
    db.execute('CREATE TABLE lineage (event_json TEXT)')
    for i in range(3):
        record = dict(id=f'device-{i}', sources=['mdns'], name='same', created_at=str(i), last_seen=str(i))
        db.execute('INSERT INTO devices VALUES (?, ?, ?)', (record['id'], str(i), json.dumps(record)))
    return db


def test_preserves_history_and_does_not_write():
    db = database()
    db.execute('INSERT INTO observations VALUES (?)', ('device-1',))
    before = db.total_changes
    plan = module.build_plan(db)
    assert plan['candidate_redirect_count'] == 2
    assert plan['groups'][0]['canonical_id'] == 'device-0'
    assert plan['groups'][0]['history_rows_to_preserve']['device-1']['observations'] == 1
    assert db.total_changes == before


def test_nested_reference_selects_canonical_and_conflicts_block():
    db = database()
    db.execute('INSERT INTO lineage VALUES (?)', (json.dumps({'nested': ['device-2']}),))
    assert module.build_plan(db)['groups'][0]['canonical_id'] == 'device-2'
    db.execute('INSERT INTO lineage VALUES (?)', ('device-1',))
    plan = module.build_plan(db)
    assert plan['candidate_redirect_count'] == 0
    assert plan['groups'][0]['canonical_id'] is None


def test_metadata_differences_prevent_merging():
    db = database()
    raw = db.execute('SELECT record_json FROM devices WHERE id=?', ('device-2',)).fetchone()[0]
    record = json.loads(raw)
    record['name'] = 'different'
    db.execute('UPDATE devices SET record_json=? WHERE id=?', (json.dumps(record), 'device-2'))
    assert module.build_plan(db)['candidate_redirect_count'] == 1


def test_shared_ip_outside_exact_group_requires_identity_review():
    db = database()
    for device_id, raw in db.execute('SELECT id, record_json FROM devices').fetchall():
        record = json.loads(raw)
        record['ip_addresses'] = ['192.0.2.1']
        db.execute('UPDATE devices SET record_json=? WHERE id=?', (json.dumps(record), device_id))
    record = dict(id='existing', sources=['mdns', 'neighbor'], ip_addresses=['192.0.2.1'])
    db.execute('INSERT INTO devices VALUES (?, ?, ?)', ('existing', '0', json.dumps(record)))
    plan = module.build_plan(db)
    assert plan['groups'][0]['shared_ip_review_required'] is True
    assert plan['groups'][0]['outside_group_shared_ip_count'] == 1
    assert 'existing' not in plan['groups'][0]['proposed_redirects']
