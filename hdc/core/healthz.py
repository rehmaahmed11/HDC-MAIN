"""A liveness/readiness endpoint the deployment can actually trust.

    GET /healthz        -> 200 {"ok": true, ...}   the app is serving
    GET /healthz?deep=1 -> also proves the database answers

WHY THIS EXISTS (PRD workstream D5)
-----------------------------------
Before this, nothing outside the application could answer "is the app healthy?"
There *was* ``/deploy/health`` on the deploy hook, but that is a different
question: it reports whether the last ``git pull`` succeeded.  A host can have
pulled perfectly and still be unable to serve a single request — a broken
import, a database that will not open, a schema migration that failed.  Nothing
noticed, because nothing asked.

The endpoint is deliberately NOT a route in ``hdc/routes/``:

* it must answer before a user session exists, so it cannot sit behind
  ``login_required`` or the permission layer;
* it must be cheap enough to poll every few seconds, so it does not render a
  template or touch the ORM unless ``?deep=1`` is passed;
* it must leak nothing.  The response carries a status word and the app
  version — never a path, a stack trace, a row count or a schema detail, all of
  which are useful to someone probing a deployment.

What "healthy" means here, in order of increasing cost:

  shallow (default)  the WSGI application is constructed and can route a
                     request.  This is what a load balancer or a post-deploy
                     smoke step should call: if it fails, nothing else works.
  deep (?deep=1)     additionally ``SELECT 1`` against the database.  Use this
                     from the post-deploy check described in the PRD (E1),
                     which should fail a release when it is unhealthy.

A failure returns 503, never 200 with ``ok: false``, because every health
checker in existence treats "HTTP 200" as healthy and many never read the body.
"""

from __future__ import annotations

from flask import jsonify, request

from hdc.extensions import db


def register(flask_app):
    """Register ``/healthz``.

    Registered directly on the application rather than as a domain route, and
    declared ``public`` in ``hdc/core/route_access.py`` — a health endpoint that
    needs a login is an oxymoron.
    """

    @flask_app.route('/healthz', methods=['GET'])
    def hdc_healthz():
        deep = request.args.get('deep') in ('1', 'true', 'yes')
        payload = {'ok': True, 'status': 'healthy', 'checks': {}}

        if deep:
            try:
                db.session.execute(db.text('SELECT 1'))
                payload['checks']['database'] = 'ok'
            except Exception:
                # Deliberately not str(exc): an error string can contain the
                # database path or a connection URI, which is exactly what a
                # probe should not learn.
                db.session.rollback()
                return jsonify({
                    'ok': False,
                    'status': 'unhealthy',
                    'checks': {'database': 'error'},
                }), 503
        else:
            payload['checks']['application'] = 'ok'

        # One short, harmless fact so an operator can tell which build answered.
        payload['version'] = (flask_app.config.get('HDC_VERSION')
                              or flask_app.config.get('APP_VERSION')
                              or 'unknown')
        return jsonify(payload), 200
