"""Material hierarchy for project cost reporting; never posts financial data."""
from collections import OrderedDict

from hdc.models.materials import (MaterialCategory, MaterialClassification,
                                  MaterialSubcategory, Purchase, UsageLogV2)
from hdc.services.project_costs import item_group_key, project_entries


def project_material_hierarchy(project_id, *, stage_id=None, date_from=None, date_to=None,
                               category_filter=None, subcategory_filter=None):
    data = project_entries(project_id, head='material', stage_id=stage_id,
                           date_from=date_from, date_to=date_to)
    purchase_ids = [r['_hdc_id'] for r in data['rows'] if r['_hdc_entity'] == 'hdc_purchase']
    usage_ids = [r['_hdc_id'] for r in data['rows'] if r['_hdc_entity'] == 'hdc_usage_log_v2']
    purchases = {p.id: p for p in Purchase.query.filter(Purchase.id.in_(purchase_ids)).all()}
    usages = {u.id: u for u in UsageLogV2.query.filter(UsageLogV2.id.in_(usage_ids)).all()}
    classifications = {(c.material_kind, c.material_id): c for c in MaterialClassification.query.all()}
    categories = {c.id: c for c in MaterialCategory.query.all()}
    subs = {s.id: s for s in MaterialSubcategory.query.all()}
    groups = OrderedDict()
    total = 0.0
    count = 0
    for row in data['rows']:
        if row['_hdc_entity'] == 'hdc_purchase':
            p = purchases.get(row['_hdc_id'])
            if p is None:
                continue
            classification = classifications.get(('legacy', p.material_id))
            category_id = classification.category_id if classification else None
        else:
            u = usages.get(row['_hdc_id'])
            if u is None:
                continue
            classification = classifications.get(('v2', u.material_id))
            # Purchase-line overrides are authoritative for usage when present.
            purchase = u.purchase
            category_id = (purchase.category_id if purchase and purchase.category_id
                           else (u.material.category_id if u.material else None))
        category = categories.get(category_id)
        sub = subs.get(classification.subcategory_id) if classification else None
        if not category or not sub or sub.category_id != category_id:
            sub = None
        cat_key = category.id if category else None
        sub_key = sub.id if sub else None
        if category_filter is not None and category_filter != (str(cat_key) if cat_key else 'unclassified'):
            continue
        if subcategory_filter is not None and subcategory_filter != (str(sub_key) if sub_key else 'unclassified'):
            continue
        total += row['impact']
        count += 1
        cat_group = groups.setdefault(cat_key, {'name': category.name if category else 'Uncategorized',
                                                'amount': 0.0, 'subgroups': OrderedDict()})
        sub_group = cat_group['subgroups'].setdefault(sub_key, {'name': sub.name if sub else 'Uncategorized subcategory',
                                                               'amount': 0.0, 'items': OrderedDict()})
        key = item_group_key(row)
        item = sub_group['items'].setdefault(key, {'key': key, 'name': row['source'], 'unit': row['unit'],
                                                    'quantity': 0.0, 'has_qty': False, 'unquantified': False,
                                                    'amount': 0.0, 'count': 0, 'rows': []})
        amount = row['impact']
        cat_group['amount'] += amount
        sub_group['amount'] += amount
        item['amount'] += amount
        item['count'] += 1
        item['rows'].append(row)
        if row['qty'] is not None:
            item['has_qty'] = True
            item['quantity'] += row['qty']
        if not row['qty'] and amount:
            item['unquantified'] = True
    for group in groups.values():
        for subgroup in group['subgroups'].values():
            for item in subgroup['items'].values():
                item['avg_rate'] = (item['amount'] / item['quantity']
                                    if item['quantity'] and not item['unquantified'] else None)
    return {'groups': groups, 'grand_total': total, 'entry_count': count}
