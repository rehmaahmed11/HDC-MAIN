"""Project → Costs: the cost breakdown tab.

    /hdc/projects/<pid>/costs        by item / by entry / by stage
    /hdc/projects/<pid>/costs.csv    the same rows as CSV

Read-only.  Every number comes from ``hdc/services/project_costs.py``, which
only reads tables other modules own, so this page cannot change a ledger, a
payment or a project.

Design notes that matter for review:

* It is a separate module and a separate page, NOT a rewrite of the project
  detail page.  The project page gains one tab link; nothing on it moves.
* ``view`` and the filters live in the query string, so every state is
  linkable, bookmarkable and back-button safe - and it is testable without a
  browser.
* ``entry`` opens the exact rows behind one item, which is what makes the
  totals auditable.  The filter key is the service's own grouping key, so the
  drilled-in rows always add up to the row that was clicked.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta

from flask import Response, flash, redirect, render_template, request, url_for
from flask_login import login_required

from hdc.models.projects import Project
from hdc.models.materials import MaterialCategory, MaterialSubcategory
from hdc.services.project_costs import (
    COST_HEADS,
    HEAD_LABELS,
    project_cost_summary,
    project_entries,
    project_items,
    item_group_key,
    project_stages,
)

VIEWS = ('item', 'entry', 'stage', 'material')


def _parse_day(raw):
    raw = (raw or '').strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, '%Y-%m-%d').date()
    except ValueError:
        return None


def _filters():
    """Read the filter set from the query string, defensively."""
    view = (request.args.get('view') or 'item').strip().lower()
    if view not in VIEWS:
        view = 'item'

    head = (request.args.get('head') or '').strip().lower()
    if head not in COST_HEADS:
        head = None

    stage_id = request.args.get('stage_id', type=int) or None

    date_to = _parse_day(request.args.get('date_to'))
    date_from = _parse_day(request.args.get('date_from'))
    # a swapped range is a typo, not an error: put it the right way round
    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from

    return {
        'view': view,
        'head': head,
        'stage_id': stage_id,
        'date_from': date_from,
        'date_to': date_to,
        'item': (request.args.get('item') or '').strip() or None,
        'material_category': (request.args.get('material_category') or '').strip() or None,
        'material_subcategory': (request.args.get('material_subcategory') or '').strip() or None,
    }


def _query_string(flt, **overrides):
    """Build a URL query string, dropping empties so URLs stay readable."""
    merged = dict(flt)
    merged.update(overrides)
    params = {}
    for key, value in merged.items():
        if value in (None, '', 0):
            continue
        params[key] = value.isoformat() if isinstance(value, date) else value
    return params


def register(app):
    """Register the Project Costs tab."""

    @app.route('/hdc/projects/<int:pid>/costs')
    @login_required
    def hdc_project_costs(pid):
        project = Project.query.get_or_404(pid)
        flt = _filters()

        summary = project_cost_summary(
            project, date_from=flt['date_from'], date_to=flt['date_to'])

        items = entries = stages = material_hierarchy = None
        focused_item = None
        item_rows = []

        if flt['view'] == 'material':
            from hdc.services.material_hierarchy import project_material_hierarchy
            material_hierarchy = project_material_hierarchy(
                project.id, stage_id=flt['stage_id'], date_from=flt['date_from'], date_to=flt['date_to'],
                category_filter=flt['material_category'], subcategory_filter=flt['material_subcategory'])
        elif flt['view'] == 'stage':
            stages = project_stages(
                project.id, stage_id=flt['stage_id'], head=flt['head'],
                date_from=flt['date_from'], date_to=flt['date_to'])
        elif flt['view'] == 'entry':
            entries = project_entries(
                project.id, stage_id=flt['stage_id'], head=flt['head'],
                date_from=flt['date_from'], date_to=flt['date_to'])
        else:
            items = project_items(
                project.id, stage_id=flt['stage_id'], head=flt['head'],
                date_from=flt['date_from'], date_to=flt['date_to'])

        # drilling into one item: show only its entries, but keep the item
        # header so the operator can see what the rows belong to
        if flt['item'] and flt['view'] == 'item':
            detail = project_entries(
                project.id, stage_id=flt['stage_id'],
                date_from=flt['date_from'], date_to=flt['date_to'])
            item_rows = [r for r in detail['rows']
                         if item_group_key(r) == flt['item']]
            # Old bookmarks did not contain the unit. Resolve them only when
            # they identify one group, never combine incompatible units.
            if not item_rows and not flt['item'].startswith('v2-'):
                legacy = [r for r in detail['rows']
                          if f"{r['head']}::{(r['source'] or '-').strip()}" == flt['item']]
                if len({item_group_key(r) for r in legacy}) == 1:
                    item_rows = legacy
            if item_rows:
                total = sum(r['impact'] for r in item_rows)
                focused_item = {
                    'name': item_rows[0]['source'],
                    'head': item_rows[0]['head'],
                    'head_label': item_rows[0]['head_label'],
                    'unit': item_rows[0]['unit'],
                    'quantity': (sum(float(r['qty']) for r in item_rows
                                     if r['qty'] is not None)
                                 if any(r['qty'] is not None for r in item_rows)
                                 else None),
                    'amount': total,
                    'entry_count': len(item_rows),
                }
            else:
                # the key no longer matches anything (filters changed): say so
                # rather than showing an empty panel with no explanation
                flash('That item has no entries in the current filter.', 'warning')

        stage_options = [
            {'id': st['id'], 'name': st['name']}
            for st in project_stages(project.id)['stages']
        ]

        def qs_with(**overrides):
            """Build a URL query dict for this page, overriding some keys.

            Passed into the template rather than installed as a global Jinja
            filter: this page needs it, and adding a filter would touch shared
            code for one caller.
            """
            return _query_string(flt, **overrides)

        return render_template(
            'projects/project_costs.html',
            p=project,
            flt=flt,
            summary=summary,
            item_view=items,
            entries=entries,
            stages=stages,
            material_hierarchy=material_hierarchy,
            material_category_options=MaterialCategory.query.order_by(MaterialCategory.name).all() if material_hierarchy is not None else [],
            material_subcategory_options=MaterialSubcategory.query.order_by(MaterialSubcategory.name).all() if material_hierarchy is not None else [],
            focused_item=focused_item,
            item_rows=item_rows,
            head_labels=HEAD_LABELS,
            head_options=[{'id': h, 'name': HEAD_LABELS[h]} for h in COST_HEADS],
            stage_options=stage_options,
            qs_with=qs_with,
            today=date.today(),
        )

    @app.route('/hdc/projects/<int:pid>/costs.csv')
    @login_required
    def hdc_project_costs_csv(pid):
        project = Project.query.get_or_404(pid)
        flt = _filters()

        data = project_entries(
            project.id, stage_id=flt['stage_id'], head=('material' if flt['view'] == 'material' else flt['head']),
            date_from=flt['date_from'], date_to=flt['date_to'])

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        hierarchy_rows = None
        if flt['view'] == 'material':
            from hdc.services.material_hierarchy import project_material_hierarchy
            hierarchy = project_material_hierarchy(project.id, stage_id=flt['stage_id'],
                       date_from=flt['date_from'], date_to=flt['date_to'],
                       category_filter=flt['material_category'], subcategory_filter=flt['material_subcategory'])
            hierarchy_rows = [(cat['name'], sub['name'], row)
                              for cat in hierarchy['groups'].values()
                              for sub in cat['subgroups'].values()
                              for item in sub['items'].values() for row in item['rows']]
            writer.writerow(['Category', 'Subcategory', 'Date', 'Head', 'Stage', 'Item / Source',
                             'Details', 'Qty', 'Unit', 'Rate', 'Amount'])
        else:
            writer.writerow(['Date', 'Head', 'Stage', 'Item / Source', 'Details',
                             'Qty', 'Unit', 'Rate', 'Amount'])
        rows = hierarchy_rows if hierarchy_rows is not None else [(None, None, row) for row in data['rows']]
        def csv_text(value):
            text = str(value or '')
            return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r')) else text

        for category_name, subcategory_name, row in rows:
            prefix = [csv_text(category_name), csv_text(subcategory_name)] if hierarchy_rows is not None else []
            writer.writerow(prefix + [
                row['dt'].strftime('%Y-%m-%d') if row['dt'] else '',
                row['head_label'],
                csv_text(row['stage_name']),
                csv_text(row['source']),
                csv_text(row['details']),
                (str(row['qty']) if hierarchy_rows is not None else f"{row['qty']:.4g}") if row['qty'] is not None else '',
                csv_text(row['unit']),
                (str(row['rate']) if hierarchy_rows is not None else f"{row['rate']:.4g}") if row['rate'] is not None else '',
                f"{row['amount']:.2f}",
            ])
        writer.writerow([])
        writer.writerow((['', ''] if hierarchy_rows is not None else []) +
                        ['', '', '', '', '', '', '', 'Total', f"{(hierarchy['grand_total'] if hierarchy_rows is not None else data['grand_total']):.2f}"])

        filename = f"{project.project_code or 'project'}-costs.csv"
        return Response(
            buffer.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': f'attachment; filename="{filename}"'},
        )
