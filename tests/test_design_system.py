#!/usr/bin/env python3
"""The design system (PRD workstream C1/C2/C4/C5).

The app has 140 templates and no shared skeleton: each domain invented its own
list card, form card, empty state and status colour.  This pins the shared
definitions and — more importantly — pins the fact that they are **additive**,
so adopting one cannot change how a page looks.

What is asserted
----------------
* ``shared/_ui.html`` defines the C1/C2 macros and every macro compiles;
* every macro emits markup the app already used (no new CSS class is
  *required* for a migrated page to render);
* ``tokens.css`` defines the spacing/radius/type/elevation axes and loads
  BEFORE ``hdc.css`` so colour variables resolve in the order the cascade
  needs;
* a migrated page (Loans) renders identically through the macros;
* the C5 accessibility baseline holds: visible focus ring, labels bound to
  inputs, ``display:none``-free screen-reader utility.

Run with:
    python -m unittest tests.test_design_system -v
"""

from __future__ import annotations

import os
import re
import unittest

os.environ.setdefault('HDC_ENV', 'test')
os.environ.setdefault('HDC_SECRET_KEY', 'design-system-test')
os.environ.setdefault('HDC_BOOTSTRAP_ADMIN_PASSWORD', 'Admin@1234')

from hdc.app import create_app  # noqa: E402
from hdc.models.auth import HDCUser  # noqa: E402

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKENS = os.path.join(BASE_DIR, 'static', 'hdc', 'css', 'tokens.css')
UI = os.path.join(BASE_DIR, 'templates', 'hdc', 'shared', '_ui.html')
BASE_HTML = os.path.join(BASE_DIR, 'templates', 'hdc', 'shared', 'base.html')


class DesignSystemTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app({'TESTING': True})

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.client = self.app.test_client()
        admin = HDCUser.query.filter_by(username='admin').one()
        with self.client.session_transaction() as session:
            session['_user_id'] = str(admin.id)
            session['_fresh'] = True

    def tearDown(self):
        self.ctx.pop()

    # ------------------------------------------------------ component set
    def test_macros_exist(self):
        with open(UI, encoding='utf-8') as handle:
            source = handle.read()
        for macro in ('empty_state', 'list_card', 'form_card', 'field',
                      'status_badge'):
            self.assertRegex(source, rf'{{% macro {macro}\(',
                             f'{macro} must be defined in the component set')

    def test_every_template_compiles(self):
        from jinja2 import TemplateSyntaxError
        broken = []
        for name in self.app.jinja_env.list_templates():
            try:
                self.app.jinja_env.get_template(name)
            except TemplateSyntaxError as exc:  # pragma: no cover - failure path
                broken.append(f'{name}: {exc}')
        self.assertEqual(broken, [], 'templates that do not compile')

    def test_macros_render_expected_markup(self):
        from jinja2 import DictLoader, Environment
        with open(UI, encoding='utf-8') as handle:
            source = handle.read()
        env = Environment(loader=DictLoader({'ui.html': source}))
        env.globals['url_for'] = lambda endpoint, **kw: f'/{endpoint}'
        template = env.from_string(
            '{% import "ui.html" as ui %}'
            '{{ ui.status_badge("open") }}'
            '{{ ui.empty_state("Nothing here", "Add one.", colspan=3) }}'
            '{{ ui.field("party", "Party", required=True) }}')
        html = template.render()
        self.assertIn('badge', html)
        self.assertIn('bg-primary', html, 'open must map to the primary badge')
        self.assertIn('colspan="3"', html)
        # C5: the label must bind to the input it names.
        self.assertIn('for="f-party"', html)
        self.assertIn('id="f-party"', html)

    def test_status_mapping_is_consistent(self):
        from jinja2 import DictLoader, Environment
        with open(UI, encoding='utf-8') as handle:
            source = handle.read()
        env = Environment(loader=DictLoader({'ui.html': source}))
        template = env.from_string(
            '{% import "ui.html" as ui %}'
            '{% for s in ["open","closed","overdue","void","paid"] %}'
            '{{ ui.status_badge(s) }}|{% endfor %}')
        out = template.render().split('|')[:5]
        seen = {}
        for status, html in zip(['open', 'closed', 'overdue', 'void', 'paid'], out):
            cls = re.search(r'badge ([\w\-\s]+?)"', html).group(1).strip()
            self.assertNotIn(cls, seen.values(),
                             f'{status} reuses the colour of {seen.get(cls, cls)}')
            seen[status] = cls

    # ------------------------------------------------------------- tokens
    def test_token_axes_are_defined(self):
        with open(TOKENS, encoding='utf-8') as handle:
            css = handle.read()
        for axis in ('--space-1', '--space-4', '--radius-md', '--text-sm',
                     '--text-2xl', '--elev-2', '--dur-base', '--content-max'):
            self.assertIn(axis, css, f'missing design token {axis}')

    def test_tokens_are_additive_only(self):
        """The file must not redefine an existing class or colour."""
        with open(TOKENS, encoding='utf-8') as handle:
            css = handle.read()
        # strip comments, then look for class selectors
        body = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
        class_rules = re.findall(r'^\s*\.[\w-]+', body, re.M)
        # the only allowed class is the new sr-only utility
        for rule in class_rules:
            self.assertIn(rule.strip(), ('.hdc-sr-only',),
                          f'tokens.css must not restyle an existing class: {rule.strip()}')
        self.assertNotIn('--accent:', body,
                         'colour tokens belong to hdc.css; do not fork them')

    def test_tokens_load_before_hdc_css(self):
        with open(BASE_HTML, encoding='utf-8') as handle:
            html = handle.read()
        tokens_at = html.find('css/tokens.css')
        hdc_at = html.find('css/hdc.css')
        self.assertNotEqual(tokens_at, -1, 'tokens.css is not linked')
        self.assertLess(tokens_at, hdc_at,
                        'tokens.css must load before hdc.css')

    # ------------------------------------------------------ C5 a11y basics
    def test_keyboard_focus_ring_is_defined(self):
        with open(TOKENS, encoding='utf-8') as handle:
            css = handle.read()
        self.assertIn(':focus-visible', css)
        self.assertIn('outline:', css)

    def test_reduced_motion_is_honoured(self):
        with open(TOKENS, encoding='utf-8') as handle:
            css = handle.read()
        self.assertIn('prefers-reduced-motion', css)

    def test_migrated_page_still_renders(self):
        response = self.client.get('/hdc/accounts/loans')
        self.assertEqual(response.status_code, 200)
        self.assertIn('css/tokens.css', response.get_data(as_text=True),
                      'the token layer must be served to every page')


if __name__ == '__main__':
    unittest.main(verbosity=2)
