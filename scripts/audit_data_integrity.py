#!/usr/bin/env python3
"""Read-only SQLite orphan/scope audit. Never imports or bootstraps the app.

Usage: python scripts/audit_data_integrity.py --db /absolute/path/hdc_erp.db
Exit: 0 clean, 1 findings, 2 unable to complete. Back up before any repair.
"""
import argparse
import json
from pathlib import Path
import sqlite3


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def audit(connection):
    """Use an existing connection, without changing data or committing it."""
    tables = {r[0] for r in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'hdc_%'")}
    columns = {t: {r[1] for r in connection.execute(f'PRAGMA table_info({quote(t)})')}
               for t in tables}
    findings = []
    # SQLite checks declared foreign keys, including disabled-enforcement legacy data.
    for table, rowid, parent, key in connection.execute('PRAGMA foreign_key_check'):
        findings.append({'check': 'foreign_key_orphan', 'table': table,
                         'row_id': rowid, 'parent_table': parent, 'foreign_key': key})

    def check(kind, table, sql):
        cursor = connection.execute(sql)
        count = 0
        sample = []
        for row in cursor:
            count += 1
            if len(sample) < 20:
                sample.append(row[0])
        if count:
            findings.append({'check': kind, 'table': table, 'count': count,
                             'sample_ids': sample})

    for table in sorted(tables):
        cols = columns[table]
        if {'id', 'project_id', 'stage_id'} <= cols and 'hdc_stage' in tables:
            check('stage_project_mismatch', table,
                  f'SELECT r.id FROM {quote(table)} r JOIN hdc_stage s ON s.id=r.stage_id '
                  'WHERE r.project_id IS NOT NULL AND r.project_id != s.project_id')
        if {'id', 'purchase_id', 'material_id'} <= cols and 'hdc_purchase_v2' in tables:
            check('purchase_material_mismatch', table,
                  f'SELECT r.id FROM {quote(table)} r JOIN hdc_purchase_v2 p ON p.id=r.purchase_id '
                  'WHERE r.material_id != p.material_id')

    # Known polymorphic references have no database FK. Do not guess unknown types.
    sources = {'expense': 'hdc_expense', 'owner_payment': 'hdc_owner_payment',
               'personal_expense': 'hdc_personal_expense', 'office_expense': 'hdc_office_expense',
               'purchase_v2_paid': 'hdc_purchase_v2',
               'labour_ledger_advance': 'hdc_labour_ledger',
               'labour_ledger_payment': 'hdc_labour_ledger',
               'labour_ledger_tip': 'hdc_labour_ledger'}
    tx = 'hdc_account_txn'
    if {'id', 'source_type', 'source_id'} <= columns.get(tx, set()):
        for source, parent in sources.items():
            if parent not in tables:
                continue
            sql = (f'SELECT t.id FROM {quote(tx)} t LEFT JOIN {quote(parent)} p ON p.id=t.source_id '
                   'WHERE t.source_type=? AND t.source_id IS NOT NULL AND p.id IS NULL')
            ids = [r[0] for r in connection.execute(sql, (source,))]
            if ids:
                findings.append({'check': 'missing_transaction_source', 'source_type': source,
                                 'table': tx, 'count': len(ids), 'sample_ids': ids[:20]})
            if 'is_void' in columns[tx] and 'is_void' in columns[parent]:
                stale = [r[0] for r in connection.execute(
                    f'SELECT t.id FROM {quote(tx)} t JOIN {quote(parent)} p ON p.id=t.source_id '
                    'WHERE t.source_type=? AND COALESCE(t.is_void, 0)=0 AND p.is_void=1', (source,))]
                if stale:
                    findings.append({'check': 'active_transaction_void_source', 'source_type': source,
                                     'table': tx, 'count': len(stale), 'sample_ids': stale[:20]})
    return {'tables_checked': len(tables), 'findings': findings,
            'clean': not findings, 'read_only': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True, help='Existing SQLite database; opened mode=ro')
    args = parser.parse_args()
    try:
        path = Path(args.db).expanduser().resolve(strict=True)
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as connection:
            connection.execute('PRAGMA query_only=ON')
            connection.execute('BEGIN')  # consistent snapshot across checks
            report = audit(connection)
            if not report['tables_checked']:
                raise ValueError('No HDC tables found; check the database path.')
        print(json.dumps(report, indent=2))
        return 0 if report['clean'] else 1
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(json.dumps({'error': str(exc), 'read_only': True}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
