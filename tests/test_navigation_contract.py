#!/usr/bin/env python3
"""Keep every page reachable — or explicitly, deliberately, not.

Before this test the sidebar was a hand-written literal inside
``base.html`` and nothing connected it to the route table.  A page could be
built, tested, and still be unreachable from every screen because no one
remembered to add a row.  That is exactly what happened to
``/hdc/accounts/new-transaction/subcategories`` (no inbound link anywhere) and
to the whole Loans feature (no page at all).

This test closes that class of bug by making the connection explicit:

* every user-facing page route must be **in the navigation**, or
  **referenced by some template**, or
  **listed in ``INTENTIONAL_UNLINKED`` with a reason**.

Anything else fails, and names the endpoint.  Adding a genuinely private page
is still allowed — it just has to be written down, which is what turns an
accident into a decision.

Run with:
    HDC_BOOTSTRAP_ADMIN_PASSWORD='Admin@1234' \\
        python -m unittest tests.test_navigation_contract -v
"""

from __future__ import annotations

import os
import re
import unittest

os.environ.setdefault('HDC_ENV', 'test')
os.environ.setdefault('HDC_SECRET_KEY', 'navigation-contract-test')
os.environ.setdefault('HDC_BOOTSTRAP_ADMIN_PASSWORD', 'Admin@1234')

from hdc.app import create_app  # noqa: E402
from hdc.core.navigation import (  # noqa: E402
    NAV_SECTIONS,
    nav_endpoints,
    nav_prefixes,
)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
TEMPLATES = os.path.join(ROOT, 'templates', 'hdc')

# Pages that are reachable only by direct URL, on purpose.
# Every entry needs a reason. Removing an entry here should make the test pass
# on its own — that is how we notice when a page gets wired up properly.
INTENTIONAL_UNLINKED = {
    # JSON endpoints used by JavaScript on other pages (not user navigation).
    'hdc_api_expense_categories_options',
    'hdc_api_next_office_staff_code',
    'hdc_api_next_worker_code',
    'hdc_api_office_expense_categories',
    'hdc_api_office_staff_options',
    'hdc_api_receiving_accounts',
    'hdc_api_row_actors',
    'hdc_api_serials_in_store',
    'hdc_api_serials_inventory_summary',
    'hdc_api_serials_out_of_store',
    'hdc_api_subcontractors_options',
    'hdc_api_suppliers_options',
    'hdc_api_tool_audit',
    'hdc_api_tool_dashboard',
    'hdc_api_tools_available',
    'hdc_api_workers_options',
    # Authentication round trip.
    'hdc_logout',
    'hdc_root',
    # JSON lookup for callers that only hold a category id; the transaction
    # form renders every subcategory up front and needs no round-trip.
    'hdc_new_transaction_subcategories',
    # Exports and downloads: linked from a button, never a nav row.
    'hdc_project_report_csv',
    'hdc_project_report_pdf',
    'hdc_project_report_xlsx',
    # Money Center's own JSON API, called by that page's JavaScript.
    'hdc_money_center_api_accounts',
    'hdc_money_center_api_diagram',
    'hdc_money_center_api_entry_config',
    'hdc_money_center_api_flows',
    'hdc_money_center_api_kpis',
    'hdc_money_center_api_pending',
    'hdc_money_center_api_quick_post',
    # Detail/edit pages: reached from a list row, never a nav row.
    'hdc_party_ledger',
    'hdc_project_detail',
    'hdc_worker_ledger',
    'hdc_subcontractor_ledger',
    'hdc_account_ledger',
    'hdc_stage_ledger',
}


def _normalise(path):
    """Drop query strings / fragments so prefixes compare cleanly."""
    return path.split('?')[0].split('#')[0]


class NavigationContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app({'TESTING': True})

    # ------------------------------------------------------------------ data
    def test_navigation_is_non_empty_and_well_formed(self):
        """Every section and link carries the keys the template reads."""
        self.assertTrue(NAV_SECTIONS, 'navigation must not be empty')
        for section in NAV_SECTIONS:
            for key in ('id', 'label', 'icon', 'roles', 'links'):
                self.assertIn(key, section, f'section missing {key}: {section}')
            self.assertTrue(section['links'], f"section {section['id']} is empty")
            for link in section['links']:
                for key in ('label', 'icon', 'endpoint', 'match'):
                    self.assertIn(key, link, f"link missing {key}: {link}")
                self.assertTrue(link['match'],
                                f"link {link['label']} has no match prefixes")

    def test_every_nav_endpoint_exists(self):
        """A renamed/removed endpoint must fail here, not in the browser."""
        with self.app.test_request_context('/'):
            for endpoint in nav_endpoints():
                self.assertIn(endpoint, self.app.view_functions,
                              f'navigation points at a missing endpoint: {endpoint}')

    def test_section_ids_are_unique(self):
        ids = [s['id'] for s in NAV_SECTIONS]
        self.assertEqual(len(ids), len(set(ids)), f'duplicate section ids: {ids}')

    def test_no_duplicate_endpoints_across_sections(self):
        seen = []
        for section in NAV_SECTIONS:
            for link in section['links']:
                seen.append(link['endpoint'])
        dupes = {e for e in seen if seen.count(e) > 1}
        self.assertFalse(dupes, f'endpoint linked twice: {sorted(dupes)}')

    # -------------------------------------------------------------- coverage
    def _page_endpoints(self):
        """User-facing pages: /hdc/ GET, no arguments, not a download."""
        out = {}
        for rule in self.app.url_map.iter_rules():
            path = str(rule)
            if not path.startswith('/hdc/'):
                continue
            if rule.arguments or 'GET' not in rule.methods:
                continue
            out[rule.endpoint] = path
        return out

    def _template_referenced(self):
        """Every endpoint any template calls url_for() on."""
        refs = set()
        pattern = re.compile(r"""url_for\(\s*['"]([A-Za-z0-9_.]+)['"]""")
        for dirpath, _dirs, files in os.walk(TEMPLATES):
            for name in files:
                if not name.endswith('.html'):
                    continue
                with open(os.path.join(dirpath, name), encoding='utf-8',
                          errors='replace') as fh:
                    refs.update(pattern.findall(fh.read()))
        return refs

    def test_every_page_is_reachable_or_deliberately_not(self):
        """The headline check: no page may be orphaned by accident."""
        pages = self._page_endpoints()
        linked = self._template_referenced() | nav_endpoints()
        orphans = {
            endpoint: path
            for endpoint, path in pages.items()
            if endpoint not in linked and endpoint not in INTENTIONAL_UNLINKED
        }
        if orphans:
            lines = '\n'.join(f'  {path:52s} {endpoint}'
                              for endpoint, path in sorted(orphans.items()))
            self.fail(
                'These pages are reachable from nowhere:\n' + lines +
                '\n\nWire them into templates or hdc/core/navigation.py, or add '
                'them to INTENTIONAL_UNLINKED with a reason.'
            )

    def test_allow_list_has_no_stale_entries(self):
        """A page wired up later must not stay on the allow-list silently."""
        pages = self._page_endpoints()
        linked = self._template_referenced() | nav_endpoints()
        stale = sorted(
            entry for entry in INTENTIONAL_UNLINKED
            if entry in pages and entry in linked
        )
        self.assertFalse(
            stale,
            'These are on INTENTIONAL_UNLINKED but are now linked — remove '
            f'them from the allow-list: {stale}',
        )

    def test_allow_list_only_names_real_endpoints(self):
        known = set(self.app.view_functions)
        missing = sorted(e for e in INTENTIONAL_UNLINKED if e not in known)
        self.assertFalse(missing,
                         f'allow-list names endpoints that no longer exist: {missing}')

    # ------------------------------------------------- active-row behaviour
    def test_longest_prefix_wins(self):
        """A child page must light its own row, not its parent's."""
        prefixes = nav_prefixes()
        self.assertEqual(prefixes, sorted(prefixes, key=len, reverse=True),
                         'prefixes should be supplied longest-first')

        def winner(path):
            path = _normalise(path)
            for prefix in prefixes:
                if path.startswith(prefix):
                    return prefix
            return None

        # /hdc/accounts/manage must resolve to the more specific prefix if one
        # exists; with none it falls back to the Accounts row (/hdc/accounts).
        self.assertEqual(winner('/hdc/accounts/manage'), '/hdc/accounts')
        # The transaction register is its own row, more specific than Accounts.
        self.assertEqual(winner('/hdc/accounts/cashflow/register'),
                         '/hdc/accounts/cashflow/register')
        # A deep project page belongs to Projects.
        self.assertEqual(winner('/hdc/projects/12/owner_payment'), '/hdc/projects')
        # Tool pages belong to HDC Tools.
        self.assertEqual(winner('/hdc/tool-rental/audit/7'), '/hdc/tool-rental')

    def test_rendered_sidebar_matches_the_data(self):
        """The template must render exactly what navigation.py declares."""
        client = self.app.test_client()
        page = client.get('/hdc/login').data.decode()
        token = re.search(r'name="_csrf_token" value="([^"]+)"', page).group(1)
        client.post('/hdc/login', data={
            'username': 'admin', 'password': 'Admin@1234', '_csrf_token': token,
        })
        html = client.get('/hdc/').data.decode()
        nav_html = re.search(r'<nav id="sidebar".*?</nav>', html, re.S).group(0)

        for section in NAV_SECTIONS:
            self.assertIn(f'data-hdc-nav-section="{section["id"]}"', nav_html,
                          f'section {section["id"]} missing from rendered nav')
            for link in section['links']:
                with self.app.test_request_context('/'):
                    from flask import url_for
                    href = url_for(link['endpoint'])
                self.assertIn(f'href="{href}"', nav_html,
                              f'link {link["label"]} ({href}) not rendered')


if __name__ == '__main__':
    unittest.main(verbosity=2)
