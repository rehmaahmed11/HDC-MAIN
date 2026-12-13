#!/usr/bin/env python3
"""Freeze the app's public surface so no refactor can silently drop a feature.

This is the guardrail for ``PRD_WIRING_PLAN.md``: that plan promises the
redesign keeps *every* current option and feature.  That promise is worth
nothing as prose, so it is encoded here as a checked-in manifest.

The manifest (``qa/feature_contract.json``) is a snapshot of the observable
surface at the time it was taken:

  * every URL rule (path + endpoint + methods) served by the app
  * every ORM model and its table name
  * every template that exists
  * the static frontend assets

Run:

    python scripts/check_feature_contract.py            # verify against manifest
    python scripts/check_feature_contract.py --update    # rewrite the manifest

Verification fails when anything is *removed or renamed*.  Additions are
reported but never fail: the plan is allowed to add, never to subtract.
Removals are only allowed in the same change that updates the manifest, which
makes deleting a feature a visible, reviewable act instead of an accident.
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'qa' / 'feature_contract.json'
sys.path.insert(0, str(ROOT))


def snapshot():
    """Collect the observable surface from a booted app (throwaway DB)."""
    with tempfile.TemporaryDirectory(prefix='hdc-contract-') as tmp:
        os.environ.update(
            HDC_ENV='test',
            HDC_SECRET_KEY='feature-contract-only',
            HDC_BOOTSTRAP_ADMIN_PASSWORD='Contract-only-123!',
            HDC_INSTANCE_DIR=tmp,
            HDC_DB_PATH=tmp + '/contract.db',
        )
        from hdc.app import create_app
        from hdc.extensions import db

        app = create_app({'TESTING': True})

        rules = []
        for rule in app.url_map.iter_rules():
            methods = sorted(m for m in rule.methods if m not in ('HEAD', 'OPTIONS'))
            rules.append({
                'url': str(rule),
                'endpoint': rule.endpoint,
                'methods': methods,
            })
        rules.sort(key=lambda r: (r['url'], r['endpoint']))

        with app.app_context():
            models = []
            for mapper in db.Model.registry.mappers:
                models.append({
                    'model': mapper.class_.__name__,
                    'table': mapper.local_table.name,
                })
            models.sort(key=lambda m: m['model'])
            db.session.remove()
            db.engine.dispose()

        templates = sorted(
            str(p.relative_to(ROOT / 'templates' / 'hdc'))
            for p in (ROOT / 'templates' / 'hdc').rglob('*.html')
        )
        assets = sorted(
            str(p.relative_to(ROOT / 'static' / 'hdc'))
            for p in (ROOT / 'static' / 'hdc').rglob('*') if p.is_file()
        )

    return {
        'note': 'Frozen public surface. Regenerate only with --update, and only '
                'when a removal is intentional. Additions never need an update.',
        'rules': rules,
        'models': models,
        'templates': templates,
        'assets': assets,
    }


def _index(items, key):
    return {i[key]: i for i in items}


def verify(current, frozen):
    """Return (removed, added) per section. Only `removed` is fatal."""
    report = {}
    for section in ('rules', 'models', 'templates', 'assets'):
        key = {'rules': 'url', 'models': 'model'}.get(section)
        if key:
            cur = _index(current[section], key)
            old = _index(frozen[section], key)
            removed = []
            for k, old_row in old.items():
                if k not in cur:
                    removed.append(f'{k}  [{old_row.get("endpoint", old_row.get("table", ""))}]')
                elif section == 'rules' and cur[k]['methods'] != old_row['methods']:
                    removed.append(
                        f'{k}  methods changed {old_row["methods"]} -> {cur[k]["methods"]}')
            added = [k for k in cur if k not in old]
        else:
            cur = set(current[section])
            old = set(frozen[section])
            removed = sorted(old - cur)
            added = sorted(cur - old)
        report[section] = {'removed': sorted(removed), 'added': sorted(added)}
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--update', action='store_true',
                    help='rewrite the manifest from the current app')
    args = ap.parse_args()

    current = snapshot()

    if args.update:
        MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST.write_text(json.dumps(current, indent=2) + '\n')
        print(f'feature contract written: {MANIFEST.relative_to(ROOT)}')
        print(f"  rules={len(current['rules'])} models={len(current['models'])} "
              f"templates={len(current['templates'])} assets={len(current['assets'])}")
        return 0

    if not MANIFEST.exists():
        print(f'missing {MANIFEST.relative_to(ROOT)} — run with --update first')
        return 2

    frozen = json.loads(MANIFEST.read_text())
    report = verify(current, frozen)

    total_removed = sum(len(v['removed']) for v in report.values())
    total_added = sum(len(v['added']) for v in report.values())

    for section, data in report.items():
        if data['removed'] or data['added']:
            print(f"{section}: +{len(data['added'])} / -{len(data['removed'])}")
            for row in data['removed']:
                print(f"   REMOVED  {row}")
            for row in data['added']:
                print(f"   added    {row}")

    if total_removed:
        print()
        print(f'FEATURE CONTRACT VIOLATED — {total_removed} surface item(s) removed.')
        print('If a removal is intended, rerun with --update in the same commit')
        print('and say why in the message. Otherwise restore the feature.')
        return 1

    print(f'feature contract: OK — nothing removed '
          f'({total_added} addition(s) allowed)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
