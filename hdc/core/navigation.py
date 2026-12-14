"""The sidebar, expressed as data instead of a template literal.

Before this module the whole navigation lived as a ~78-line ``{% set %}``
literal inside ``templates/hdc/shared/base.html``.  That had three costs:

* it could not be unit-tested, so a link pointing at a renamed endpoint was
  only discovered by a user clicking it;
* it could drift away from the real route table with nothing to notice;
* every merge that touched navigation conflicted in the same template.

Here the same information is a plain tuple of dicts.  The template renders the
identical structure, so **the markup, ordering, icons, badges, notes, role
ceilings, ``admin_only`` flags and longest-prefix matching are all unchanged** —
only the place the data is written down has moved.

``build_sections()`` resolves each link's ``endpoint`` with ``url_for`` at
request time, which keeps behaviour identical to the template's own
``url_for`` calls (and keeps redirects such as ``/project-estimation`` →
``/hdc/project-estimation`` working).

The regression test ``tests/test_navigation_contract.py`` pins that every
non-API page route is either reachable from this navigation or explicitly
listed as intentionally unlinked, so a new page cannot be born unreachable.
"""

from flask import url_for

# Each section: id, label, icon, roles (empty = everyone), links.
# Each link: label, icon, endpoint, match prefixes, and optional flags.
# `permission` overrides the page id used for read-access checks; when absent
# the template derives it from the resolved URL, exactly as before.
NAV_SECTIONS = (
    {
        'id': 'overview',
        'label': 'Overview',
        'icon': 'fa-gauge-high',
        'roles': (),
        'links': (
            {'label': 'Dashboard', 'icon': 'fa-tachometer-alt',
             'endpoint': 'hdc_dashboard', 'permission': 'dashboard',
             'match': ('/hdc/', '/hdc/kpi')},
            {'label': 'Alerts', 'icon': 'fa-bell',
             'endpoint': 'hdc_alerts', 'permission': 'alerts',
             'match': ('/hdc/alerts',)},
        ),
    },
    {
        'id': 'projects',
        'label': 'Projects & Estimation',
        'icon': 'fa-project-diagram',
        'roles': (),
        'links': (
            {'label': 'Projects', 'icon': 'fa-project-diagram',
             'endpoint': 'hdc_projects',
             'match': ('/hdc/projects', '/hdc/cost-entries')},
            {'label': 'Stages', 'icon': 'fa-layer-group',
             'endpoint': 'hdc_stage_overview',
             'match': ('/hdc/stages', '/hdc/stage/')},
            {'label': 'Estimation', 'icon': 'fa-calculator',
             'endpoint': 'hdc_estimation',
             'match': ('/hdc/estimation',)},
            {'label': 'Project Estimation', 'icon': 'fa-list-check',
             'endpoint': 'hdc_project_estimation',
             'match': ('/hdc/project-estimation', '/project-estimation')},
        ),
    },
    {
        'id': 'workforce',
        'label': 'Workforce',
        'icon': 'fa-people-group',
        'roles': (),
        'links': (
            {'label': 'Subcontractors', 'icon': 'fa-hard-hat',
             'endpoint': 'hdc_subcontractors',
             'match': ('/hdc/subcontractor',)},
            {'label': 'Workers', 'icon': 'fa-users-cog',
             'endpoint': 'hdc_workers', 'permission': 'workers',
             'match': ('/hdc/workers',)},
            {'label': 'Labour Card', 'icon': 'fa-id-card',
             'endpoint': 'hdc_labour_card', 'permission': 'labour_card',
             'note': 'worker card & payable', 'match': ('/hdc/labour-card',)},
            {'label': 'Trades', 'icon': 'fa-people-carry-box',
             'endpoint': 'hdc_trades',
             'match': ('/hdc/trades',)},
            {'label': 'Timekeeping', 'icon': 'fa-calendar-check',
             'endpoint': 'hdc_attendance',
             'match': ('/hdc/timekeeping', '/hdc/attendance')},
            {'label': 'Payroll', 'icon': 'fa-money-check-dollar',
             'endpoint': 'hdc_payroll',
             'match': ('/hdc/payroll',)},
        ),
    },
    {
        'id': 'costs',
        'label': 'Costs & Overheads',
        'icon': 'fa-file-invoice-dollar',
        'roles': (),
        'links': (
            {'label': 'Expenses', 'icon': 'fa-receipt',
             'endpoint': 'hdc_expenses',
             'match': ('/hdc/expenses',)},
            {'label': 'Expense Categories', 'icon': 'fa-tags',
             'endpoint': 'hdc_expense_categories',
             'match': ('/hdc/expense_categories',)},
            {'label': 'Office Management', 'icon': 'fa-building-user',
             'endpoint': 'hdc_office_management',
             'match': ('/hdc/office-management',)},
            {'label': 'Personal Management', 'icon': 'fa-handshake',
             'endpoint': 'hdc_personal_management',
             'match': ('/hdc/personal-management',)},
        ),
    },
    {
        'id': 'materials',
        'label': 'Materials & Tools',
        'icon': 'fa-boxes-stacked',
        'roles': (),
        'links': (
            {'label': 'Purchases', 'icon': 'fa-cart-flatbed',
             'endpoint': 'hdc_purchase_v2_page',
             'match': ('/hdc/purchase-v2', '/hdc/purchases', '/hdc/materials',
                       '/api/v2/purchase')},
            {'label': 'HDC Tools', 'icon': 'fa-screwdriver-wrench',
             'endpoint': 'hdc_tool_rental_dashboard',
             'match': ('/hdc/tool-rental',)},
        ),
    },
    {
        'id': 'parties',
        'label': 'Parties',
        'icon': 'fa-user-group',
        'roles': (),
        'links': (
            {'label': 'All Parties', 'icon': 'fa-address-book',
             'endpoint': 'hdc_parties',
             'note': 'directory & ledger', 'match': ('/hdc/parties',)},
        ),
    },
    {
        'id': 'reports',
        'label': 'Reports',
        'icon': 'fa-chart-line',
        'roles': (),
        'links': (
            {'label': 'Reports', 'icon': 'fa-chart-bar',
             'endpoint': 'hdc_reports',
             'match': ('/hdc/reports',)},
            {'label': 'Glance Report', 'icon': 'fa-gauge-high',
             'endpoint': 'hdc_reports_glance',
             'match': ('/hdc/reports/glance',)},
            {'label': 'Financial Position', 'icon': 'fa-scale-balanced',
             'endpoint': 'hdc_financial_position',
             'match': ('/hdc/reports/position',)},
        ),
    },
    {
        'id': 'accounts',
        'label': 'Accounts & Cash',
        'icon': 'fa-wallet',
        'roles': ('admin', 'accountant'),
        'links': (
            {'label': 'Accounts', 'icon': 'fa-wallet',
             'endpoint': 'hdc_accounts_hub',
             'match': ('/hdc/accounts',)},
            {'label': 'Record Money', 'icon': 'fa-sack-dollar',
             'endpoint': 'hdc_money_center',
             'match': ('/hdc/accounts/money-center',)},
            {'label': 'Transaction History', 'icon': 'fa-receipt',
             'endpoint': 'hdc_cashflow_register', 'admin_only': True,
             'match': ('/hdc/accounts/cashflow/register',)},
            {'label': 'Shared Expenses', 'icon': 'fa-users-rectangle',
             'endpoint': 'hdc_shared_expenses', 'permission': 'shared_expenses',
             'admin_only': True, 'match': ('/hdc/accounts/shared',)},
            # PRD D1: the loan book. Before this, services/loans.py was fully
            # built but unreachable, and the app pointed at a page that did
            # not exist.
            {'label': 'Loans', 'icon': 'fa-handshake-angle',
             'endpoint': 'hdc_loans', 'match': ('/hdc/accounts/loans',)},
        ),
    },
    {
        'id': 'administration',
        'label': 'Administration',
        'icon': 'fa-user-gear',
        'roles': ('admin',),
        'links': (
            {'label': 'Users', 'icon': 'fa-user-shield',
             'endpoint': 'hdc_users',
             'match': ('/hdc/users',)},
            {'label': 'Event Recorder', 'icon': 'fa-clipboard-list',
             'endpoint': 'hdc_event_recorder',
             'match': ('/hdc/event-recorder',)},
            {'label': 'Settings', 'icon': 'fa-gear',
             'endpoint': 'hdc_settings',
             'match': ('/hdc/settings',)},
        ),
    },
)


def build_sections():
    """Resolve :data:`NAV_SECTIONS` into the structure the template renders.

    Endpoints are resolved with ``url_for`` so the template no longer has to
    call it 29 times inline.  A link whose endpoint has gone missing would
    raise ``BuildError`` here — which is exactly the point: it fails loudly in
    a test rather than silently rendering a broken row.
    """
    sections = []
    for section in NAV_SECTIONS:
        links = []
        for link in section['links']:
            row = {
                'label': link['label'],
                'icon': link['icon'],
                'href': url_for(link['endpoint']),
                'match': list(link['match']),
            }
            if link.get('permission'):
                row['permission'] = link['permission']
            if link.get('admin_only'):
                row['admin_only'] = True
            if link.get('badge'):
                row['badge'] = link['badge']
            if link.get('note'):
                row['note'] = link['note']
            links.append(row)
        sections.append({
            'id': section['id'],
            'label': section['label'],
            'icon': section['icon'],
            'roles': list(section['roles']),
            'links': links,
        })
    return sections


def nav_endpoints():
    """Every endpoint the navigation links to (used by the contract test)."""
    return {link['endpoint'] for section in NAV_SECTIONS for link in section['links']}


def nav_prefixes():
    """Every ``match`` prefix, longest first (used by the contract test)."""
    prefixes = [p for section in NAV_SECTIONS
                for link in section['links'] for p in link['match']]
    return sorted(set(prefixes), key=len, reverse=True)
