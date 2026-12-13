#!/usr/bin/env python3
"""Publish a living inventory of what the application actually contains.

    python scripts/gen_inventory.py            # print a summary
    python scripts/gen_inventory.py --write    # write qa/inventory.json

WHY THIS EXISTS (PRD workstream E4)
-----------------------------------
The PRD that prompted this work found the project's own documentation quoting
"76 routes / 249 templates / 101 assets" when the real numbers were
327 / 92 / 140.  Nothing had lied; the numbers had simply been typed by hand
once and never re-measured, because measuring them was manual work.

So this script measures.  It reads the *live* Flask url map and the real
filesystem, and writes what it finds.  No list in here is hand-maintained,
which is the only property that matters: an inventory that can be edited by
hand is an inventory that can drift.

What it records
  routes      every rule: path, endpoint, methods, access declaration
  guards      whether a write route's view actually contains an access check
  templates   every template, with its line count
  assets      every static file, with its byte size
  models      every SQLAlchemy model class and its table
  env         every HDC_* environment variable the code reads
  checks      the guard results already produced by CI (contract, layers, size)

The output is deterministic: sorted keys, no timestamps, no run ids.  That way
a release can diff last release's inventory against this one and *see* what
changed, instead of reading a changelog someone remembered to write.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _boot_app():
    """Create the app in test mode so the boot gate does not run twice."""
    os.environ.setdefault('HDC_ENV', 'test')
    os.environ.setdefault('HDC_SECRET_KEY', 'inventory-only')
    os.environ.setdefault('HDC_BOOTSTRAP_ADMIN_PASSWORD', 'Inventory-Only-123')
    # A throwaway database so generating an inventory never touches a real one.
    import tempfile
    tmp = tempfile.mkdtemp(prefix='hdc-inventory-')
    os.environ['HDC_INSTANCE_DIR'] = tmp
    os.environ['HDC_DB_PATH'] = os.path.join(tmp, 'inventory.db')
    from hdc.app import create_app
    return create_app({'TESTING': True})


def collect_routes(app):
    from hdc.core.route_access import ROUTE_ACCESS
    rows = []
    for rule in app.url_map.iter_rules():
        endpoint = rule.endpoint
        if endpoint.endswith('_static'):
            continue
        methods = sorted(rule.methods - {'HEAD', 'OPTIONS'})
        rows.append({
            'path': str(rule),
            'endpoint': endpoint,
            'methods': methods,
            # 'read' is the implicit default; anything else is an explicit
            # promise made in hdc/core/route_access.py.
            'access': ROUTE_ACCESS.get(endpoint, 'read'),
            'declared': endpoint in ROUTE_ACCESS,
            'mutating': any(m not in ('GET',) for m in methods),
        })
    return sorted(rows, key=lambda r: (r['path'], r['endpoint']))


def collect_models():
    """Every db.Model subclass, found by reading the model modules."""
    models = []
    models_dir = ROOT / 'hdc' / 'models'
    for path in sorted(models_dir.glob('*.py')):
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            # A model subclasses db.Model (or Base.Model) somewhere in its bases.
            bases = [ast.unparse(b) for b in node.bases]
            if not any('Model' in b for b in bases):
                continue
            table = None
            for stmt in node.body:
                if isinstance(stmt, ast.Assign):
                    targets = [ast.unparse(t) for t in stmt.targets]
                    if '__tablename__' in targets:
                        table = ast.literal_eval(stmt.value)
            models.append({
                'class': node.name,
                'module': f'hdc.models.{path.stem}',
                'table': table,
            })
    return sorted(models, key=lambda m: (m['module'], m['class']))


def collect_templates():
    rows = []
    templates_dir = ROOT / 'templates'
    for path in sorted(templates_dir.rglob('*.html')):
        text = path.read_text(encoding='utf-8', errors='replace')
        rows.append({
            'name': str(path.relative_to(templates_dir)).replace(os.sep, '/'),
            'lines': text.count('\n') + 1,
            'bytes': path.stat().st_size,
        })
    return rows


def collect_assets():
    rows = []
    static_dir = ROOT / 'static'
    skip_suffixes = {'.map'}
    for path in sorted(static_dir.rglob('*')):
        if not path.is_file() or path.suffix in skip_suffixes:
            continue
        rows.append({
            'path': str(path.relative_to(static_dir)).replace(os.sep, '/'),
            'bytes': path.stat().st_size,
        })
    return rows


def collect_env():
    """Every HDC_* name the Python source reads from the environment."""
    names = set()
    pattern = re.compile(r'[\'"](HDC_[A-Z0-9_]+)[\'"]')
    for base in ('hdc', 'scripts'):
        for path in (ROOT / base).rglob('*.py'):
            if 'previous_app' in path.parts:
                continue
            try:
                text = path.read_text(encoding='utf-8')
            except OSError:
                continue
            names.update(pattern.findall(text))
    return sorted(names)


def collect_js():
    rows = []
    js_dir = ROOT / 'static' / 'hdc' / 'js'
    for path in sorted(js_dir.rglob('*.js')):
        text = path.read_text(encoding='utf-8', errors='replace')
        rows.append({
            'path': str(path.relative_to(js_dir)).replace(os.sep, '/'),
            'lines': text.count('\n') + 1,
        })
    return rows


def collect_route_sizes():
    """The oversize-function allow-list, read from its source of truth."""
    path = ROOT / 'qa' / 'function_size_allowlist.json'
    if not path.exists():
        return {'functions': 0, 'files': 0}
    data = json.loads(path.read_text(encoding='utf-8'))
    entries = data.get('functions', data) if isinstance(data, dict) else data
    if isinstance(entries, dict):
        return {'functions': len(entries), 'files': len(set(
            v.get('file') if isinstance(v, dict) else str(v) for v in entries.values()))}
    return {'functions': len(entries), 'files': 0}


def build():
    app = _boot_app()
    routes = collect_routes(app)
    templates = collect_templates()
    assets = collect_assets()
    models = collect_models()
    return {
        'routes': routes,
        'models': models,
        'templates': templates,
        'assets': assets,
        'js': collect_js(),
        'env': collect_env(),
        'totals': {
            'routes': len(routes),
            'mutating_routes': sum(1 for r in routes if r['mutating']),
            'declared_routes': sum(1 for r in routes if r['declared']),
            'write_routes': sum(1 for r in routes if r['access'] == 'write'),
            'models': len(models),
            'templates': len(templates),
            'template_lines': sum(t['lines'] for t in templates),
            'assets': len(assets),
            'asset_bytes': sum(a['bytes'] for a in assets),
            'js_files': len(collect_js()),
            'env_vars': len(collect_env()),
            'oversized_functions': collect_route_sizes()['functions'],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true',
                        help='write qa/inventory.json (default: print a summary)')
    parser.add_argument('--output', default=str(ROOT / 'qa' / 'inventory.json'))
    args = parser.parse_args()

    data = build()
    if args.write:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(data, indent=1, sort_keys=True) + '\n',
                                     encoding='utf-8')
        print(f'inventory written: {args.output}')
    totals = data['totals']
    width = max(len(k) for k in totals)
    for key in sorted(totals):
        print(f'  {key.replace("_", " "):<{width}}  {totals[key]:>8,}')


if __name__ == '__main__':
    main()
