import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest


@pytest.fixture
def rehearsal(monkeypatch):
    scripts = Path(__file__).resolve().parents[1] / 'scripts'
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location('rehearsal', scripts / 'rehearse_duplicate_cleanup.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixture_db(path=':memory:'):
    db = sqlite3.connect(path)
    db.executescript('''
    CREATE TABLE devices(id TEXT PRIMARY KEY, created_at TEXT, last_seen TEXT, record_json TEXT);
    CREATE TABLE observations(id INTEGER PRIMARY KEY, device_id TEXT REFERENCES devices(id) ON DELETE CASCADE,
      source TEXT, observed_at TEXT, observation_json TEXT);
    CREATE TABLE identity_keys(identity_key TEXT, kind TEXT, device_id TEXT REFERENCES devices(id) ON DELETE CASCADE,
      first_seen TEXT, last_seen TEXT, PRIMARY KEY(identity_key,device_id));
    CREATE TABLE control_audit(device_id TEXT, detail_json TEXT);
    ''')
    for i in range(3):
        date = f'2026-10-0{i+1}T00:00:00Z'
        record = dict(id=f'd{i}', created_at=date, last_seen=date, sources=['mdns'], names=['TV'])
        db.execute('INSERT INTO devices VALUES (?,?,?,?)', (f'd{i}', date, date, json.dumps(record)))
        db.execute('INSERT INTO observations VALUES (?,?,?,?,?)', (i, f'd{i}', 'mdns', date, json.dumps({'original':i})))
        db.execute('INSERT INTO identity_keys VALUES (?,?,?,?,?)', ('name:tv','name',f'd{i}',date,date))
    db.commit()
    return db


def test_history_key_bounds_and_canonical_references_survive(rehearsal):
    db = fixture_db()
    db.execute('INSERT INTO control_audit VALUES (?,?)', ('d1', json.dumps({'nested':['d1']})))
    db.commit()
    original_history = db.execute('SELECT id, observation_json FROM observations ORDER BY id').fetchall()
    report = rehearsal.consolidate_copy(db)
    assert report['devices_after'] == 1
    assert report['observations_before'] == report['observations_after'] == 3
    assert db.execute('SELECT id FROM devices').fetchall() == [('d1',)]
    assert db.execute('SELECT DISTINCT device_id FROM observations').fetchall() == [('d1',)]
    assert db.execute('SELECT id, observation_json FROM observations ORDER BY id').fetchall() == original_history
    assert db.execute('SELECT first_seen,last_seen FROM identity_keys').fetchone() == ('2026-10-01T00:00:00Z','2026-10-03T00:00:00Z')
    assert db.execute('SELECT device_id FROM control_audit').fetchone() == ('d1',)
    assert rehearsal.consolidate_copy(db)['redirects'] == 0


def test_failure_rolls_back_entire_transform(rehearsal):
    db = fixture_db()
    db.execute('UPDATE identity_keys SET kind=? WHERE device_id=?', ('different','d2'))
    db.commit()
    before = list(db.iterdump())
    with pytest.raises(ValueError, match='Conflicting identity'):
        rehearsal.consolidate_copy(db)
    assert list(db.iterdump()) == before


def test_cli_preserves_source_and_refuses_existing_destination(rehearsal, tmp_path):
    source, output = tmp_path/'source.sqlite3', tmp_path/'copy.sqlite3'
    db = fixture_db(source)
    db.close()
    before = source.read_bytes()
    command = [sys.executable, rehearsal.__file__, str(source), str(output)]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)['devices_after'] == 1
    assert source.read_bytes() == before
    after = output.read_bytes()
    assert subprocess.run(command, capture_output=True).returncode != 0
    assert output.read_bytes() == after
    assert subprocess.run([sys.executable, rehearsal.__file__, str(source), str(source)], capture_output=True).returncode != 0
    assert source.read_bytes() == before


def test_multiple_protected_ids_block_group(rehearsal):
    db = fixture_db()
    db.executemany('INSERT INTO control_audit VALUES (?,?)', [('d0','{}'),('d1','{}')])
    db.commit()
    before = list(db.iterdump())
    assert rehearsal.consolidate_copy(db)['redirects'] == 0
    assert list(db.iterdump()) == before
