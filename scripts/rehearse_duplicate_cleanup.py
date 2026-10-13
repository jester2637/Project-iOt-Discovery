#!/usr/bin/env python3
"""Rehearse exact-duplicate consolidation on a NEW copy; never apply to source."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import time

from plan_duplicate_cleanup import build_plan


def moment(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Timestamp must include timezone')
    return parsed


def consolidate_copy(db):
    """Internal transactional transform for disposable copies and test fixtures."""
    if db.in_transaction:
        raise ValueError('Connection already has a transaction')
    db.execute('PRAGMA foreign_keys=ON')
    if db.execute("SELECT count(*) FROM sqlite_master WHERE type='trigger'").fetchone()[0]:
        raise ValueError('Unexpected triggers require review')
    db.execute('BEGIN IMMEDIATE')
    try:
        plan = build_plan(db)
        observations_before = db.execute('SELECT count(*) FROM observations').fetchone()[0]
        devices_before = db.execute('SELECT count(*) FROM devices').fetchone()[0]
        redirects = 0
        moved_observations = 0
        for group in plan['groups']:
            mapping = group['proposed_redirects']
            if not mapping:
                continue
            canonical = group['canonical_id']
            # Keep referenced canonical IDs. Never rewrite audit/control lineage.
            if set(mapping).intersection(group['protected_references']):
                raise ValueError('A donor has protected references')
            members = [canonical, *mapping]
            records = [db.execute(
                'SELECT created_at, last_seen, record_json FROM devices WHERE id=?', (member,)
            ).fetchone() for member in members]
            if any(record is None for record in records):
                raise ValueError('Plan member missing')
            created = min((record[0] for record in records), key=moment)
            seen = max((record[1] for record in records), key=moment)
            payload = json.loads(records[0][2])
            payload.update(created_at=created, last_seen=seen)
            db.execute('UPDATE devices SET created_at=?, last_seen=?, record_json=? WHERE id=?',
                       (created, seen, json.dumps(payload), canonical))
            for donor in mapping:
                moved_observations += db.execute(
                    'UPDATE observations SET device_id=? WHERE device_id=?', (canonical, donor)
                ).rowcount
                for key, kind, first, last in db.execute(
                    'SELECT identity_key, kind, first_seen, last_seen FROM identity_keys WHERE device_id=?',
                    (donor,),
                ).fetchall():
                    existing = db.execute(
                        'SELECT kind, first_seen, last_seen FROM identity_keys WHERE identity_key=? AND device_id=?',
                        (key, canonical),
                    ).fetchone()
                    if existing:
                        if kind != existing[0]:
                            raise ValueError('Conflicting identity key kinds')
                        first = min(first, existing[1], key=moment)
                        last = max(last, existing[2], key=moment)
                        db.execute('UPDATE identity_keys SET first_seen=?, last_seen=? WHERE identity_key=? AND device_id=?',
                                   (first, last, key, canonical))
                    else:
                        db.execute('INSERT INTO identity_keys VALUES (?, ?, ?, ?, ?)',
                                   (key, kind, canonical, first, last))
                db.execute('DELETE FROM identity_keys WHERE device_id=?', (donor,))
                if db.execute('DELETE FROM devices WHERE id=?', (donor,)).rowcount != 1:
                    raise ValueError('Unexpected deletion count')
                redirects += 1
        observations_after = db.execute('SELECT count(*) FROM observations').fetchone()[0]
        devices_after = db.execute('SELECT count(*) FROM devices').fetchone()[0]
        if observations_after != observations_before or devices_after != devices_before - redirects:
            raise ValueError('Conservation check failed')
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Foreign-key integrity check failed')
        db.commit()
        return dict(rehearsal_only=True, devices_before=devices_before, devices_after=devices_after,
                    redirects=redirects, observations_before=observations_before,
                    observations_after=observations_after, moved_observations=moved_observations,
                    shared_ip_groups_requiring_review=sum(g['shared_ip_review_required'] for g in plan['groups']))
    except BaseException:
        db.rollback()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('new_copy', type=Path)
    args = parser.parse_args()
    source, destination = args.source.resolve(), args.new_copy.resolve()
    partial = destination.with_name(destination.name + '.partial')
    if source == destination or destination.exists() or partial.exists():
        raise SystemExit('Destination must be new; existing files will not be modified')
    os.umask(0o077)
    # Reserve the path exclusively; failed runs retain a clearly marked partial copy.
    os.close(os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    started = time.monotonic()

    def progress(status, remaining, total):
        if time.monotonic() - started > 600:
            raise TimeoutError('Snapshot copy exceeded ten minutes')

    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as src:
        src.execute('BEGIN')
        src.execute('SELECT count(*) FROM devices').fetchone()
        with sqlite3.connect(partial) as dst:
            src.backup(dst, pages=2048, progress=progress, sleep=0.01)
            if dst.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError('Copied database failed integrity check')
            report = consolidate_copy(dst)
            if dst.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError('Rehearsal result failed integrity check')
        dst.close()
    src.close()
    with partial.open('rb') as completed:
        os.fsync(completed.fileno())
    # Link avoids replacing a destination created while this rehearsal ran.
    os.link(partial, destination)
    partial.unlink()
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
