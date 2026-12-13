#!/usr/bin/env python3
"""Regenerate ``hdc/core/route_access.py``'s endpoint table from the live app.

PRD workstream B2.  The declaration table must describe reality; typing 196
endpoint names by hand is how the first draft of this file acquired 33 names
that did not exist.  This script derives the table from the URL map instead.

Classification rules (deliberately simple and predictable):

* anything reachable without a session            -> public
* a mutating method (POST/PUT/PATCH/DELETE)       -> write
* users / settings / maintenance / event recorder -> admin
* everything else                                 -> read (implicit)

Run:

    python scripts/gen_route_access.py            # show the table it would write
    python scripts/gen_route_access.py --write    # rewrite route_access.py
"""

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'hdc' / 'core' / 'route_access.py'
sys.path.insert(0, str(ROOT))

# Endpoints reachable without a session.  /healthz belongs here (PRD D5): a
# health check that needs a login cannot be called by the thing that needs it.
PUBLIC = {'hdc_login', 'hdc_logout', 'hdc_root', 'hdc_healthz'}
ADMIN_HINTS = ('hdc_users', 'hdc_user_password', 'hdc_settings',
               'hdc_admin_maintenance', 'hdc_event_recorder')


def classify(app):
    public, admin, write = set(), set(), set()
    for rule in app.url_map.iter_rules():
        endpoint = rule.endpoint
        if endpoint.endswith('_static') or endpoint == 'static':
            continue
        if endpoint in PUBLIC:
            public.add(endpoint)
            continue
        if any(endpoint.startswith(hint) for hint in ADMIN_HINTS):
            admin.add(endpoint)
            continue
        if rule.methods & {'POST', 'PUT', 'PATCH', 'DELETE'}:
            write.add(endpoint)
    return public, admin, write


def render(names, per_line=3):
    names = sorted(names)
    lines = []
    for i in range(0, len(names), per_line):
        lines.append('    ' + ' '.join(f"'{n}'," for n in names[i:i + per_line]))
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--write', action='store_true', help='rewrite the file')
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(prefix='hdc-route-access-') as tmp:
        os.environ.update(HDC_ENV='test', HDC_SECRET_KEY='route-access-only',
                          HDC_BOOTSTRAP_ADMIN_PASSWORD='Route-only-123!',
                          HDC_INSTANCE_DIR=tmp, HDC_DB_PATH=tmp + '/routes.db')
        from hdc.app import create_app
        app = create_app({'TESTING': True})

    public, admin, write = classify(app)
    total = len(public) + len(admin) + len(write)
    print(f'public={len(public)} admin={len(admin)} write={len(write)} '
          f'(declared {total} of {len(list(app.url_map.iter_rules()))} rules)')

    if not args.write:
        print('\nrun with --write to update hdc/core/route_access.py')
        return 0

    source = TARGET.read_text(encoding='utf-8')

    def replace_block(text, marker, body):
        pattern = re.compile(
            re.escape(marker) + r' = \{\n.*?\n\}\n', re.S)
        replacement = f'{marker} = {{\n{body}\n}}\n'
        new_text, count = pattern.subn(lambda _m: replacement, text)
        if count != 1:
            raise SystemExit(f'could not locate the {marker} block')
        return new_text

    source = replace_block(source, 'PUBLIC_ENDPOINTS', render(public))
    source = replace_block(source, 'ADMIN_ENDPOINTS', render(admin))
    source = replace_block(source, 'WRITE_ENDPOINTS', render(write))

    TARGET.write_text(source, encoding='utf-8')
    print(f'rewrote {TARGET.relative_to(ROOT)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
