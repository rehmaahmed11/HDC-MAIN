"""HDC Tool Rental routes — dashboard, hub, inventory, rentals, returns,
transfers, tracking, reports.  Includes Accounts integration: payment
receiving in Cash/Bank accounts.

This package used to be one 5,118-line module whose ``register()`` was a
single 4,418-line function holding 76 nested route functions.  PRD workstream
A1 split it into the modules below.

**Nothing observable changed.**  The split is pure movement:

* every route keeps its original URL path and endpoint name;
* modules are registered in the same order the functions used to appear, so
  Flask's rule ordering (and therefore the order routes resolve) is identical;
* each function body was copied verbatim (only its indentation changed);
* the shared helpers live in :mod:`hdc.routes.tool_rental.shared`, aliased
  under their original names so no body had to be edited.

The byte-comparison proving this is in ``IMPLEMENTATION_REPORT.md``.
"""

from . import (
    shared, pages, inventory, rentals, transactions, money, audit, api,
)

# Registration order mirrors the original single-module layout.
_MODULES = (shared, pages, inventory, rentals, transactions, money, audit, api)


def register(app):
    for module in _MODULES:
        module.register(app)


# ---------------------------------------------------------------------------
# Backwards-compatible import surface.
#
# The former single module exposed every name its route functions imported
# (``record_tool_purchase``, ``Tool``, ``flash`` ...).  Tests and tooling reach
# for a few of those directly — e.g. ``tests/test_tool_photos.py`` monkeypatches
# ``tool_routes.record_tool_purchase`` to force a refusal.  Re-exporting the
# public service/model names here keeps that working, so splitting the module
# cannot break a caller.  These are re-exported, never re-implemented.
# ---------------------------------------------------------------------------
from hdc.models.tool_rental import (  # noqa: F401,E402
    TOOL_SCRAP_REASONS, Tool, ToolAudit, ToolCategory, ToolMovementLog,
    ToolPurchase, ToolRental, ToolRentalDiscount, ToolRentalItem,
    ToolRentalPayment, ToolRentalReturn, ToolRentalReturnItem,
    ToolRentalTransfer, ToolRentalTransferItem, ToolSerial,
    ToolSerialMovement,
)
from hdc.services.tool_rental import (  # noqa: F401,E402
    _ensure_tool_category, _next_rental_code, _next_tool_code, _parse_date,
    create_movement_log, discount_reason_options, get_rental_tracking_chain,
    get_receiving_accounts, global_tool_locations, known_tool_customers,
    known_tool_suppliers, post_tool_rental_payment_to_accounts,
    recalc_rental_totals, record_tool_purchase, record_tool_purchase_batch,
    record_tool_scrap, record_tool_rental_discount, rental_discount_rows,
    rental_transfer_chain, rental_outcome_filter, rental_outcomes,
    search_rentals, tool_available_for_integrity, tool_kpis, tool_purchases,
    tool_scraps, tool_stock_aggregates, void_discounts_for_payment,
    void_tool_rental_discount, void_tool_rental_payment_in_accounts,
)
from hdc.services.tool_txn_entry import (  # noqa: F401,E402
    MAINTENANCE_LABEL, record_damage_loss, record_return,
    return_from_maintenance, send_to_maintenance, stamp_reference,
    txn_form_context, txn_reference_seen,
)
from hdc.services.tool_txn_types import (  # noqa: F401,E402
    BILLING_MODES, NEW_RENTAL_TXN_TYPES, TXN_GROUPS, rental_eligible,
)
from hdc.extensions import _money_write_required, db  # noqa: F401,E402
from hdc.models.accounts import Account  # noqa: F401,E402
from hdc.models.projects import Project, Stage  # noqa: F401,E402
from flask import (  # noqa: F401,E402
    flash, g, jsonify, make_response, redirect, render_template, request,
    session, url_for,
)
from flask_login import current_user, login_required  # noqa: F401,E402
from sqlalchemy import func  # noqa: F401,E402
from sqlalchemy.orm import joinedload  # noqa: F401,E402

from .shared import (  # noqa: F401,E402
    _transfer_source_key, _transfer_location_key, _tool_project_option_label,
    _tool_project_combo_options, _new_rental_txn_type_context, _txn_group_context,
    _txn_page_config, _txn_note_text, _txn_billing_notes, _posted_return_lines,
    _txn_return_url, _txn_reference_blocked, _txn_answer,
    _answers_txn_post_as_data, _tool_txn_rental_options,
    _tool_stage_combo_options, _tool_picker_options, _parse_transfer_source_key,
    _holding_is_at_transfer_source, _apply_rental_item_edit, _posted_text,
    _strict_form_date, _tool_photo_redirect_target, _page_args, _page_context,
    _rental_form_access_allowed, _can_manage_tools, _do_tool_purchase,
    _do_tool_scrap, _new_rental_page_context, _transfer_from_parts,
    _create_transfer_rental, _audit_write_allowed, _audit_redirect,
    _audit_counts_from_form, _audit_adjust_flash,
)
