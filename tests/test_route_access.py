#!/usr/bin/env python3
"""Pin the route-access declaration (PRD workstream B2).

The problem this guards: at the baseline the money-write guard appeared in only
13 of 29 route modules, so a new money route could ship with no access decision
and nothing noticed.  ``hdc/core/route_access.py`` declares every mutating
endpoint and ``create_app()`` refuses to boot if a declared write route has no
guard in its view.

These tests keep that promise honest:

* the table must match the real URL map (no invented, no missing mutations);
* every declared write route must actually contain a write guard;
* a deliberately unguarded write route must make the app refuse to start.

Run with:
    HDC_BOOTSTRAP_ADMIN_PASSWORD='Admin@1234' \\
        python -m unittest tests.test_route_access -v
"""

from __future__ import annotations

import inspect
import os
import unittest

os.environ.setdefault('HDC_ENV', 'test')
os.environ.setdefault('HDC_SECRET_KEY', 'route-access-test')
os.environ.setdefault('HDC_BOOTSTRAP_ADMIN_PASSWORD', 'Admin@1234')

from hdc.app import create_app  # noqa: E402
from hdc.core import route_access as ra  # noqa: E402

GUARD_TOKENS = (
    '_money_write_required', '_can_manage', '_write_allowed', 'may_write',
    'write_access', '_admin_only', '_require_write',
)


class RouteAccessTableTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app({'TESTING': True})

    def test_table_names_only_real_endpoints(self):
        """No invented names: every declared endpoint must exist."""
        view_functions = set(self.app.view_functions)
        dead = sorted(e for e in ra.ROUTE_ACCESS
                      if e not in view_functions and not e.endswith('_static'))
        self.assertFalse(dead, f'table declares endpoints that do not exist: {dead}')

    def test_every_mutating_route_is_declared(self):
        """A new POST/PUT/PATCH/DELETE route cannot slip in undeclared."""
        undeclared = []
        for rule in self.app.url_map.iter_rules():
            if not (rule.methods & {'POST', 'PUT', 'PATCH', 'DELETE'}):
                continue
            if rule.endpoint in ra.ROUTE_ACCESS:
                continue
            if rule.endpoint.endswith('_static'):
                continue
            undeclared.append((rule.endpoint, str(rule)))
        self.assertFalse(
            undeclared,
            'mutating routes with no access declaration:\n' +
            '\n'.join(f'  {e}  {u}' for e, u in sorted(undeclared)) +
            '\n\nRun: python scripts/gen_route_access.py --write')

    def test_every_declared_write_route_has_a_guard(self):
        """Declaring `write` must be matched by an actual check in the view."""
        offenders = ra.write_endpoints_missing_guard(self.app)
        self.assertFalse(
            offenders,
            'declared write endpoints with no access check in their view:\n' +
            '\n'.join(f'  {e}' for e in offenders))

    def test_public_endpoints_are_minimal(self):
        """The unauthenticated surface is exactly these four, deliberately.

        Adding a name here is a security decision, so this test is written as an
        exact set rather than a subset check: a new public endpoint fails CI
        until someone confirms it.  ``hdc_healthz`` was added in PRD workstream
        D5 — a health check that requires a session cannot be called by the
        deployment that needs it, and it returns a status word and nothing else.
        """
        self.assertEqual(
            set(ra.PUBLIC_ENDPOINTS),
            {'hdc_login', 'hdc_logout', 'hdc_root', 'hdc_healthz'},
            'public surface changed — confirm it is intentional',
        )

    def test_admin_endpoints_are_admin_only(self):
        """Administration stays out of the delegable write bucket."""
        overlap = set(ra.ADMIN_ENDPOINTS) & set(ra.WRITE_ENDPOINTS)
        self.assertFalse(overlap, f'endpoints declared both admin and write: {overlap}')

    def test_declarations_are_not_empty(self):
        self.assertGreater(len(ra.WRITE_ENDPOINTS), 100,
                           'write table looks truncated')


class RouteAccessGateTest(unittest.TestCase):
    """The boot-time gate must fail loudly, not silently pass."""

    def test_boot_assertion_rejects_an_unguarded_write_route(self):
        """A write endpoint whose view has no guard must raise, naming it.

        The check reads the view's *source*, so a handler defined outside a
        guarded module is the honest simulation of a developer adding a money
        route and forgetting the decorator.
        """
        app = create_app({'TESTING': True})

        def unguarded_view():
            """Pretend to mutate data without checking write access."""
            return 'no access check here'

        app.view_functions['hdc_add_project'] = unguarded_view
        with self.assertRaises(RuntimeError) as ctx:
            ra.assert_every_route_declared(app)
        self.assertIn('hdc_add_project', str(ctx.exception))
        self.assertIn('no access check', str(ctx.exception))

    def test_boot_assertion_rejects_a_dead_table_entry(self):
        """A table entry for a removed route must also fail the boot."""
        app = create_app({'TESTING': True})
        ra.ROUTE_ACCESS['hdc_endpoint_that_never_existed'] = 'write'
        try:
            with self.assertRaises(RuntimeError) as ctx:
                ra.assert_every_route_declared(app)
            self.assertIn('hdc_endpoint_that_never_existed', str(ctx.exception))
        finally:
            del ra.ROUTE_ACCESS['hdc_endpoint_that_never_existed']

    def test_boot_assertion_passes_on_the_real_app(self):
        """The shipped app must satisfy its own table."""
        app = create_app({'TESTING': True})
        self.assertTrue(ra.assert_every_route_declared(app))


if __name__ == '__main__':
    unittest.main(verbosity=2)
