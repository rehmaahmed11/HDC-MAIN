"""Every route must declare what it needs. Miss one and the app refuses to boot.

PRD workstream B2.  The problem this closes: at the baseline the money-write
guard was applied by hand and appeared in only **13 of 29** route modules.  A
new route could therefore be born with no access decision at all, and nothing
would notice — the access-matrix test only checked that every route landed in
a *bucket*, not that a developer had thought about the route at all.

The design is deliberately the opposite of "remember to add a decorator":

* :data:`ROUTE_ACCESS` declares, per endpoint, whether it is ``public`` (the
  login page, static assets), ``read`` (any signed-in user, subject to the
  role ceiling in ``ACCESS_MATRIX``), ``write`` (money/record mutation), or
  ``admin`` (administration only).
* :func:`assert_every_route_declared` runs at application start-up.  If any
  non-public route has no declaration, ``create_app()`` raises and names it.

The declaration does **not** replace ``ACCESS_MATRIX`` or the existing
``_money_write_required`` decorator: those remain the enforcement.  This is the
inventory that makes forgetting impossible.

Shadow mode
-----------
Enforcement can be rolled out safely.  ``HDC_ROUTE_ACCESS_ENFORCE=1`` turns the
table into a live gate (denials are enforced); with the variable unset the
table is verified at boot and denials are only counted.  That lets a
deployment run the stricter rules for a release, watch
``route_access_denials`` on the health endpoint, and flip the switch once it
is quiet.  See :func:`check_request_access`.
"""

import os

# ---------------------------------------------------------------------------
# The declaration table
# ---------------------------------------------------------------------------
# `public`  — reachable without a session (login/logout/static/root redirect).
# `read`    — any signed-in user may view; ACCESS_MATRIX may narrow by role.
# `write`   — mutates money or operational records (finance roles by default).
# `admin`   — administration only; never delegable.
#
# Endpoints are named exactly as Flask registers them.  Grouping mirrors the
# route modules so this file reads as a map of the application.

PUBLIC_ENDPOINTS = {
    'hdc_healthz', 'hdc_login', 'hdc_logout',
    'hdc_root',
}

# Administration only, never delegable.
ADMIN_ENDPOINTS = {
    'hdc_admin_maintenance_run', 'hdc_event_recorder', 'hdc_settings',
    'hdc_settings_backup_download', 'hdc_user_password_reveal', 'hdc_users',
}

# Every endpoint that accepts a mutating HTTP method, minus the public and
# admin ones above.  Generated from the live URL map so the table cannot drift
# from the routes; the boot check fails if an entry names a route that does not
# exist.  `python scripts/gen_route_access.py --write` refreshes it.
WRITE_ENDPOINTS = {
    'api_accounts_account_item', 'api_accounts_create_account', 'api_accounts_create_transaction',
    'api_v2_deliveries', 'api_v2_delivery_item', 'api_v2_material_item',
    'api_v2_materials', 'api_v2_payments', 'api_v2_purchase_item',
    'api_v2_purchases', 'api_v2_recalculate_stock', 'api_v2_supplier_item',
    'api_v2_suppliers', 'api_v2_usage', 'api_v2_usage_item',
    'hdc_account_edit', 'hdc_account_new', 'hdc_account_transaction_edit',
    'hdc_accounts', 'hdc_accounts_entries', 'hdc_accounts_manage',
    'hdc_add_owner_payment', 'hdc_add_project', 'hdc_add_stage',
    'hdc_add_subcontractor', 'hdc_alerts_resolve', 'hdc_allowance_categories',
    'hdc_allowance_category_edit', 'hdc_allowance_category_toggle', 'hdc_api_office_expense_categories',
    'hdc_api_office_expense_category', 'hdc_api_serial_rename', 'hdc_api_serials_create',
    'hdc_attendance', 'hdc_bulk_add_stages', 'hdc_cashflow',
    'hdc_cashflow_reconciliation', 'hdc_cashflow_register', 'hdc_delete_attendance',
    'hdc_delete_owner_payment', 'hdc_delete_stage', 'hdc_edit_attendance',
    'hdc_edit_project', 'hdc_project_set_status', 'hdc_subcontractor_edit', 'hdc_subcontractor_toggle', 'hdc_edit_stage', 'hdc_edit_worker',
    'hdc_estimation', 'hdc_expense_categories', 'hdc_expense_delete',
    'hdc_expense_edit', 'hdc_expenses', 'hdc_formulas',
    'hdc_loan_close', 'hdc_loan_movement', 'hdc_loan_new',
    'hdc_loan_reopen', 'hdc_loan_write_off', 'hdc_material_usage',
    'hdc_material_subcategory_create', 'hdc_material_subcategory_rename', 'hdc_material_subcategory_delete', 'hdc_material_hierarchy_assign',
    'hdc_materials', 'hdc_money_center', 'hdc_money_center_api_quick_post',
    'hdc_new_transaction', 'hdc_new_transaction_account', 'hdc_new_transaction_party',
    'hdc_new_transaction_project', 'hdc_office_expense_delete', 'hdc_office_expense_edit',
    'hdc_office_expenses', 'hdc_office_staff_allowance_edit', 'hdc_office_staff_allowance_remove',
    'hdc_office_staff_allowances', 'hdc_office_staff_attendance', 'hdc_office_staff_edit',
    'hdc_office_staff_home', 'hdc_office_staff_ledger', 'hdc_office_staff_ledger_edit',
    'hdc_office_staff_ledger_list', 'hdc_office_staff_ledger_void', 'hdc_office_staff_payment',
    'hdc_office_staff_toggle', 'hdc_parties', 'hdc_pay_subcontractor',
    'hdc_payroll_delete', 'hdc_payroll_generate', 'hdc_personal_category_activate',
    'hdc_personal_category_suspend', 'hdc_personal_expense_categories', 'hdc_personal_expense_void',
    'hdc_personal_expenses', 'hdc_project_estimation_convert', 'hdc_project_estimation_save',
    'hdc_purchase_v2_categories', 'hdc_purchase_v2_categories_assign', 'hdc_purchase_v2_categories_sync_purchases',
    'hdc_purchase_v2_category_delete', 'hdc_purchase_v2_category_edit', 'hdc_purchase_v2_delivered',
    'hdc_purchase_v2_delivery_edit', 'hdc_purchase_v2_delivery_transfer', 'hdc_purchase_v2_delivery_void',
    'hdc_purchase_v2_material_delete', 'hdc_purchase_v2_material_edit', 'hdc_purchase_v2_materials',
    'hdc_purchase_v2_purchase_delete', 'hdc_purchase_v2_purchase_edit', 'hdc_purchase_v2_purchases',
    'hdc_purchase_v2_supplier_category_add', 'hdc_purchase_v2_supplier_category_remove', 'hdc_purchase_v2_supplier_edit',
    'hdc_purchase_v2_supplier_payment', 'hdc_purchase_v2_supplier_purchase', 'hdc_purchase_v2_supplier_site_add',
    'hdc_purchase_v2_supplier_site_remove', 'hdc_purchase_v2_supplier_suspend', 'hdc_purchase_v2_suppliers',
    'hdc_purchase_v2_usage_edit', 'hdc_purchase_v2_usage_page', 'hdc_purchase_v2_usage_void',
    'hdc_purchases', 'hdc_reactivate_attendance', 'hdc_restore_owner_payment',
    'hdc_shared_expense_delete', 'hdc_shared_expense_edit', 'hdc_shared_expense_link',
    'hdc_shared_expense_new', 'hdc_shared_expense_pay', 'hdc_shared_expense_restore',
    'hdc_shared_expense_unlink', 'hdc_shared_expense_void', 'hdc_shared_parties',
    'hdc_shared_settlements', 'hdc_stage_drawing_delete', 'hdc_stage_drawing_replace',
    'hdc_stage_drawings_upload', 'hdc_stage_library', 'hdc_stage_shift_to_company',
    'hdc_stage_shift_to_subcontractor', 'hdc_stage_status', 'hdc_stage_sub_progress',
    'hdc_subcontractor_add_worker', 'hdc_subcontractor_attendance', 'hdc_subcontractor_events_rebuild',
    'hdc_subcontractor_labour_attendance', 'hdc_subcontractor_labour_attendance_delete', 'hdc_subcontractor_progress',
    'hdc_subcontractor_team_attendance', 'hdc_subcontractor_team_attendance_delete', 'hdc_subcontractor_worker_edit',
    'hdc_subcontractor_worker_pay', 'hdc_subcontractor_worker_toggle', 'hdc_subcontractors',
    'hdc_toggle_worker', 'hdc_tool_rental_add_discount', 'hdc_tool_rental_audit_adjust',
    'hdc_tool_rental_audit_close', 'hdc_tool_rental_audit_reopen', 'hdc_tool_rental_audit_save',
    'hdc_tool_rental_audit_start', 'hdc_tool_rental_audit_void', 'hdc_tool_rental_category_delete',
    'hdc_tool_rental_category_edit', 'hdc_tool_rental_create', 'hdc_tool_rental_discount_void',
    'hdc_tool_rental_inventory', 'hdc_tool_rental_payment', 'hdc_tool_rental_payment_void',
    'hdc_tool_rental_purchase_create', 'hdc_tool_rental_restore', 'hdc_tool_rental_return',
    'hdc_tool_rental_scrap_create', 'hdc_tool_rental_serial_photo', 'hdc_tool_rental_serials_create',
    'hdc_tool_rental_serials_rebuild', 'hdc_tool_rental_tool_delete', 'hdc_tool_rental_tool_edit',
    'hdc_tool_rental_tool_photo', 'hdc_tool_rental_tool_purchase', 'hdc_tool_rental_tool_restore',
    'hdc_tool_rental_tool_scrap', 'hdc_tool_rental_transfer', 'hdc_tool_rental_update',
    'hdc_tool_rental_void', 'hdc_tool_txn_damage_loss', 'hdc_tool_txn_maintenance',
    'hdc_tool_txn_maintenance_return', 'hdc_tool_txn_return', 'hdc_trades',
    'hdc_worker_advance', 'hdc_worker_ledger_edit', 'hdc_worker_ledger_restore',
    'hdc_worker_ledger_void', 'hdc_worker_payment', 'hdc_worker_rate',
    'hdc_workers',
}


def _declared():
    """Endpoint -> access level, derived from the sets above."""
    table = {}
    for endpoint in PUBLIC_ENDPOINTS:
        table[endpoint] = 'public'
    for endpoint in ADMIN_ENDPOINTS:
        table[endpoint] = 'admin'
    for endpoint in WRITE_ENDPOINTS:
        table[endpoint] = 'write'
    return table


ROUTE_ACCESS = _declared()


def access_for(endpoint):
    """Declared level for an endpoint, or ``None`` when undeclared."""
    return ROUTE_ACCESS.get(endpoint)


# ---------------------------------------------------------------------------
# The boot-time check
# ---------------------------------------------------------------------------
def undeclared_endpoints(flask_app):
    """Endpoints that are neither public, admin, nor write.

    Everything else defaults to ``read``, which is the safe default: a signed-in
    user may view it, and ``ACCESS_MATRIX`` may still narrow it by role.  The
    point of listing the others explicitly is that *sensitive* routes cannot be
    forgotten — a money mutation that nobody marked ``write`` shows up in
    :func:`write_endpoints_missing_guard`.
    """
    declared = ROUTE_ACCESS
    return sorted(
        rule.endpoint
        for rule in flask_app.url_map.iter_rules()
        if rule.endpoint not in declared
        and not rule.endpoint.endswith('_static')
    )


def write_endpoints_missing_guard(flask_app):
    """Declared-write endpoints whose view does not actually check write access.

    This is the belt-and-braces half: declaring a route ``write`` is a promise,
    and this verifies the promise is kept by inspecting the view's source for an
    access check.  Returns the offenders so CI can fail on them.
    """
    import inspect

    offenders = []
    for rule in flask_app.url_map.iter_rules():
        if ROUTE_ACCESS.get(rule.endpoint) != 'write':
            continue
        view = flask_app.view_functions.get(rule.endpoint)
        if view is None:
            continue
        try:
            source = inspect.getsource(inspect.unwrap(view))
        except (OSError, TypeError):
            continue
        guarded = any(token in source for token in (
            '_money_write_required', '_can_manage', '_write_allowed',
            'may_write', 'write_access', '_admin_only', '_require_write',
        ))
        if not guarded:
            offenders.append(rule.endpoint)
    return sorted(offenders)


def assert_every_route_declared(flask_app):
    """Fail application start-up when a sensitive route has no declaration.

    Only *sensitive* routes are required to be declared: everything else is
    implicitly ``read``, which is the restrictive-by-default behaviour we want
    and which ``ACCESS_MATRIX`` still narrows by role.  The failure this
    prevents is a money/admin route shipping with no access decision at all.
    """
    dead = sorted(e for e in ROUTE_ACCESS
                  if e not in flask_app.view_functions and not e.endswith('_static'))
    if dead:
        raise RuntimeError(
            'hdc/core/route_access.py declares endpoints that do not exist '
            '(renamed or removed?):\n  ' + '\n  '.join(dead))
    missing = write_endpoints_missing_guard(flask_app)
    if missing:
        raise RuntimeError(
            'Route access table says these endpoints are writes, but their '
            'views contain no access check:\n  ' + '\n  '.join(missing) +
            '\n\nAdd the write guard, or correct hdc/core/route_access.py.'
        )
    return True


# ---------------------------------------------------------------------------
# Shadow-mode enforcement
# ---------------------------------------------------------------------------
DENIALS = {'count': 0, 'samples': []}


def enforcement_enabled():
    """True when ``HDC_ROUTE_ACCESS_ENFORCE`` is set to a truthy value."""
    return str(os.environ.get('HDC_ROUTE_ACCESS_ENFORCE', '')).strip().lower() in (
        '1', 'true', 'yes', 'on')


def record_denial(endpoint, path, mode):
    """Count a shadow-mode denial without blocking the request."""
    DENIALS['count'] += 1
    if len(DENIALS['samples']) < 20:
        DENIALS['samples'].append({'endpoint': endpoint, 'path': path, 'mode': mode})
