"""Projects, stages, drawings and owner payments.

Split out of a single 1,015-line module whose ``register()`` was a 927-line
function holding 25 nested routes (PRD workstream A1).  Pure movement: every
URL path, endpoint name and function body is unchanged, and registration
order matches the original so Flask rule ordering is identical.
"""

from . import projects, stages, drawings, payments

_MODULES = (projects, stages, drawings, payments)


def register(app):
    for module in _MODULES:
        module.register(app)


# --- backwards-compatible import surface (re-exported, never re-implemented)
from hdc.config import (  # noqa: F401
    get_runtime_settings,
)
from hdc.extensions import (  # noqa: F401
    _money_only, _money_write_required, db,
)
from hdc.models.accounts import (  # noqa: F401
    Account, OwnerPayment,
)
from hdc.models.cashflow import (  # noqa: F401
    CashFlowParty,
)
from hdc.models.materials import (  # noqa: F401
    Material, SupplierSite,
)
from hdc.models.projects import (  # noqa: F401
    Project, Stage, StageDefinition, StageDrawing, StageRateHistory,
)
from hdc.models.subcontract import (  # noqa: F401
    Subcontractor,
)
from hdc.models.workforce import (  # noqa: F401
    TimeEntry, Worker,
)
from hdc.services.accounts import (  # noqa: F401
    _ACCOUNT_COMPANY_TYPES, _accounts_post_owner_receipt, _accounts_set_void_by_source,
)
from hdc.services.aggregation import (  # noqa: F401
    _apply_aggregated_project_costs, _apply_aggregated_stage_costs, _running_projects_receivable_rows,
)
from hdc.services.lookups import (  # noqa: F401
    _next_project_code,
)
from hdc.services.parties import (  # noqa: F401
    known_client_party_names, link_project_to_party, party_by_name, party_for_project, party_name_key,
)
from hdc.services.permissions import (  # noqa: F401
    may_access_path, permission_for, permission_landing_url,
)
from hdc.services.record_permissions import (  # noqa: F401
    record_allowed,
)
from hdc.services.purchase import (  # noqa: F401
    _site_supplier_supplied_rows,
)
from hdc.services.receipts import (  # noqa: F401
    _owner_payment_recent_entries, _receipt_company_profile,
)
from hdc.services.reporting import (  # noqa: F401
    _build_stage_event_ledger,
)
from hdc.services.subcontract import (  # noqa: F401
    _log_subcontract_event, assign_subcontractors_from_form, selected_subcontractor_ids,
)
from hdc.services.timekeeping import (  # noqa: F401
    _has_recent_duplicate,
)
from hdc.utils.dates import (  # noqa: F401
    _pkt_now_naive, _pkt_today,
)
from hdc.utils.sqlite import (  # noqa: F401
    begin_sqlite_write, incoming_foreign_key_reference,
)
from hdc.utils.format import (  # noqa: F401
    _activity_at_for, _amount_to_words, _flt, _is_pdf_upload, _parse_date,
)
