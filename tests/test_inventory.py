#!/usr/bin/env python3
"""The living inventory (PRD workstream E4).

The PRD that started this work found the project's own documentation quoting
"76 routes / 249 templates / 101 assets" against a real 327 / 92 / 140.  Nothing
had lied — the numbers had been typed once and never re-measured, because
measuring them was manual.

``scripts/gen_inventory.py`` measures instead of remembering.  These tests pin
the two properties that make it worth trusting:

1. **It is measured, not typed.**  The route count it reports is the live url
   map, and the template count is the real filesystem.  If someone adds a route
   or a template, the inventory changes without anyone editing it.
2. **It is deterministic.**  Two runs produce byte-identical JSON, so a release
   can diff last release's inventory against this one and trust that any
   difference is a real change rather than run-to-run noise.

Run with:
    python -m unittest tests.test_inventory -v
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('HDC_ENV', 'test')
os.environ.setdefault('HDC_SECRET_KEY', 'inventory-test')
os.environ.setdefault('HDC_BOOTSTRAP_ADMIN_PASSWORD', 'Admin@1234')

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'gen_inventory.py'


class InventoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix='hdc-inventory-test-')
        cls.out = Path(cls.tmp) / 'inventory.json'
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--write', '--output', str(cls.out)],
            cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=300)
        if result.returncode != 0:  # pragma: no cover - setup failure
            raise AssertionError(
                f'inventory generation failed:\n{result.stdout}\n{result.stderr}')
        cls.data = json.loads(cls.out.read_text(encoding='utf-8'))

    # ------------------------------------------------------ what it records
    def test_has_every_section(self):
        for key in ('routes', 'models', 'templates', 'assets', 'js', 'env', 'totals'):
            self.assertIn(key, self.data, f'inventory is missing {key}')

    def test_routes_include_their_access_declaration(self):
        routes = {r['endpoint']: r for r in self.data['routes']}
        # A representative write route must carry its promise, not just a path.
        self.assertEqual(routes['hdc_add_project']['access'], 'write')
        self.assertTrue(routes['hdc_add_project']['mutating'])
        # And a read-only page must not be mislabelled as mutating.
        # (``hdc_login`` accepts POST, so it correctly counts as mutating.)
        self.assertFalse(routes['hdc_projects']['mutating'])
        self.assertTrue(routes['hdc_login']['mutating'])

    def test_models_carry_their_table(self):
        models = {m['class']: m for m in self.data['models']}
        self.assertIn('Project', models)
        self.assertEqual(models['Project']['table'], 'hdc_project')

    # ------------------------------------------------- measured, not typed
    def test_route_count_matches_the_live_url_map(self):
        from hdc.app import create_app
        app = create_app({'TESTING': True})
        live = {r.endpoint for r in app.url_map.iter_rules()
                if not r.endpoint.endswith('_static')}
        recorded = {r['endpoint'] for r in self.data['routes']}
        self.assertEqual(recorded, live,
                         'the inventory route list has drifted from the app')

    def test_template_count_matches_the_filesystem(self):
        on_disk = {str(p.relative_to(ROOT / 'templates')).replace(os.sep, '/')
                   for p in (ROOT / 'templates').rglob('*.html')}
        recorded = {t['name'] for t in self.data['templates']}
        self.assertEqual(recorded, on_disk)

    # ----------------------------------------------------- deterministic
    def test_two_runs_are_byte_identical(self):
        second = Path(self.tmp) / 'inventory-2.json'
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        subprocess.run(
            [sys.executable, str(SCRIPT), '--write', '--output', str(second)],
            cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=300,
            check=True)
        self.assertEqual(self.out.read_bytes(), second.read_bytes(),
                         'the inventory must not contain timestamps or run ids')

    def test_totals_agree_with_the_rows(self):
        totals = self.data['totals']
        self.assertEqual(totals['routes'], len(self.data['routes']))
        self.assertEqual(totals['templates'], len(self.data['templates']))
        self.assertEqual(totals['models'], len(self.data['models']))
        self.assertEqual(totals['assets'], len(self.data['assets']))
        # write routes are a subset of declared routes
        self.assertLessEqual(totals['write_routes'], totals['declared_routes'])
        self.assertLessEqual(totals['declared_routes'], totals['routes'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
