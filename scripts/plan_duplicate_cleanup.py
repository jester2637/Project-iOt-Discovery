#!/usr/bin/env python3
"""Read-only, conservative mDNS duplicate planner. Never modifies the database."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sqlite3


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def build_plan(connection):
    groups = defaultdict(list)
    total = 0
    ip_members = defaultdict(set)
    device_ips = {}
    for device_id, created_at, raw in connection.execute(
        'SELECT id, created_at, record_json FROM devices'
    ):
        total += 1
        record = json.loads(raw)
        device_ips[device_id] = set(record.get('ip_addresses', []))
        for address in device_ips[device_id]:
            ip_members[address].add(device_id)
        if record.get('sources') != ['mdns'] or any(
            record.get(key) for key in ('mac_addresses', 'ble_addresses', 'service_ids')
        ):
            continue
        if record.get('id') != device_id:
            raise ValueError('Device ID differs from serialized record')
        for key in ('id', 'created_at', 'last_seen'):
            record.pop(key, None)
        fingerprint = hashlib.sha256(
            json.dumps(record, sort_keys=True).encode()
        ).hexdigest()
        groups[fingerprint].append((created_at, device_id))
    groups = {key: sorted(rows) for key, rows in groups.items() if len(rows) > 1}
    candidates = {device_id for rows in groups.values() for _, device_id in rows}
    protected = defaultdict(set)
    history = defaultdict(lambda: defaultdict(int))
    tables = [row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )]
    # History/index rows require explicit migration, never cascading deletion.
    for table in ('observations', 'identity_keys'):
        if table in tables:
            for device_id, count in connection.execute(
                f'SELECT device_id, COUNT(*) FROM {quote(table)} GROUP BY device_id'
            ):
                if device_id in candidates:
                    history[device_id][table] = count
    # Scan every text field in other tables, including nested JSON/audit lineage.
    # Substring matches deliberately overprotect rather than lose references.
    pattern = re.compile('|'.join(re.escape(value) for value in sorted(candidates))) if candidates else None
    if pattern:
        for table in tables:
            if table in ('devices', 'observations', 'identity_keys', 'sqlite_sequence'):
                continue
            for row in connection.execute(f'SELECT * FROM {quote(table)}'):
                for value in row:
                    if isinstance(value, str):
                        for match in pattern.finditer(value):
                            protected[match.group()].add(table)
    output = []
    for fingerprint, rows in sorted(groups.items()):
        referenced = [device_id for _, device_id in rows if device_id in protected]
        canonical = referenced[0] if len(referenced) == 1 else rows[0][1]
        blocked = len(referenced) > 1
        members = {device_id for _, device_id in rows}
        overlapping = set()
        for device_id in members:
            for address in device_ips[device_id]:
                overlapping.update(ip_members[address])
        overlapping.difference_update(members)
        output.append({
            'fingerprint': fingerprint,
            'member_count': len(rows),
            'status': 'blocked_multiple_protected_ids' if blocked else 'candidate_requires_offline_review',
            'shared_ip_review_required': bool(overlapping),
            'outside_group_shared_ip_count': len(overlapping),
            'canonical_id': None if blocked else canonical,
            'protected_references': {key: sorted(protected[key]) for key in referenced},
            'proposed_redirects': {} if blocked else {
                device_id: canonical for _, device_id in rows if device_id != canonical
            },
            'history_rows_to_preserve': {
                device_id: dict(history[device_id]) for _, device_id in rows if history[device_id]
            },
        })
    return {
        'format_version': 1,
        'read_only': True,
        'device_count': total,
        'candidate_redirect_count': sum(len(group['proposed_redirects']) for group in output),
        'requirements_before_apply': [
            'Verified backup and stopped service; revalidate against the current database.',
            'Review mappings and references in external configuration and clients.',
            'Resolve shared-IP evidence outside each group; IP overlap is not proof of identity.',
            'Preserve observation history, identity keys, and earliest/latest timestamps.',
            'Use a separate transactional migration; this planner has no apply mode.',
        ],
        'groups': output,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    args = parser.parse_args()
    uri = args.database.resolve().as_uri() + '?mode=ro'
    with sqlite3.connect(uri, uri=True) as connection:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        print(json.dumps(build_plan(connection), indent=2))


if __name__ == '__main__':
    main()
