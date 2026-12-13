#!/usr/bin/env python3
"""The /healthz endpoint (PRD workstream D5).

Before this, nothing outside the application could answer "is the app healthy?".
There *was* ``/deploy/health``, but that reports whether the last ``git pull``
succeeded — a host can pull perfectly and still be unable to serve a request.
Nothing noticed, because nothing asked.

What is pinned here
-------------------
* it answers **without a session** (a health check behind a login is useless);
* shallow is cheap and deep proves the database;
* failure is **503, never 200 with ok:false** — every health checker in
  existence treats HTTP 200 as healthy and most never read the body;
* it leaks nothing: no path, no stack trace, no exception text;
* it is declared ``public``, so the route-access gate enforces that property
  instead of it being a comment.

Run with:
    python -m unittest tests.test_healthz -v
"""

from __future__ import annotations

import json
import os
import unittest

os.environ.setdefault('HDC_ENV', 'test')
os.environ.setdefault('HDC_SECRET_KEY', 'healthz-test')
os.environ.setdefault('HDC_BOOTSTRAP_ADMIN_PASSWORD', 'Admin@1234')

from hdc.app import create_app  # noqa: E402


class HealthzTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app({'TESTING': True})

    def setUp(self):
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()

    def tearDown(self):
        self.ctx.pop()

    def _json(self, response):
        return json.loads(response.get_data(as_text=True))

    # ------------------------------------------------------------ liveness
    def test_shallow_is_healthy_without_a_session(self):
        response = self.client.get('/healthz')
        self.assertEqual(response.status_code, 200)
        body = self._json(response)
        self.assertTrue(body['ok'])
        self.assertEqual(body['status'], 'healthy')
        self.assertEqual(body['checks']['application'], 'ok')

    def test_deep_checks_the_database(self):
        response = self.client.get('/healthz?deep=1')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._json(response)['checks']['database'], 'ok')

    # ----------------------------------------------------------- failure path
    def test_a_broken_database_returns_503_not_200(self):
        """The critical property: a health checker must be able to trust the code."""
        from hdc.extensions import db
        from unittest import mock

        broken = mock.MagicMock()
        broken.execute.side_effect = RuntimeError(
            "unable to open database file: /secret/path/do-not-leak.db")
        with mock.patch.object(db, 'session', broken):
            response = self.client.get('/healthz?deep=1')

        self.assertEqual(response.status_code, 503,
                         'a broken database must never answer 200')
        body = self._json(response)
        self.assertFalse(body['ok'])
        self.assertEqual(body['status'], 'unhealthy')

    def test_failure_does_not_leak_the_error_or_a_path(self):
        from hdc.extensions import db
        from unittest import mock

        broken = mock.MagicMock()
        broken.execute.side_effect = RuntimeError(
            "unable to open database file: /secret/path/do-not-leak.db")
        with mock.patch.object(db, 'session', broken):
            text = self.client.get('/healthz?deep=1').get_data(as_text=True)

        self.assertNotIn('/secret/path', text)
        self.assertNotIn('do-not-leak', text)
        self.assertNotIn('RuntimeError', text)
        self.assertNotIn('Traceback', text)

    # ------------------------------------------------------------- routing
    def test_healthz_is_declared_public(self):
        from hdc.core import route_access
        self.assertEqual(route_access.ROUTE_ACCESS.get('hdc_healthz'), 'public',
                         'a health check that needs a login cannot be polled')

    def test_login_is_actually_required_elsewhere(self):
        """Guard against the health endpoint being public for the wrong reason.

        A random protected route must still refuse an anonymous client, which
        proves the app's auth is working and /healthz is an explicit exception
        rather than a broken session check.
        """
        response = self.client.get('/hdc/accounts/loans')
        self.assertIn(response.status_code, (302, 401, 403),
                      'a protected page must not serve anonymously')


if __name__ == '__main__':
    unittest.main(verbosity=2)
