from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import Batch, Product, StockMovement


def get_dashboard_summary(user, as_of=None):
    today = as_of or timezone.localdate()
    in_30 = today + timedelta(days=30)
    in_60 = today + timedelta(days=60)
    in_90 = today + timedelta(days=90)

    products = list(Product.objects.with_stock(as_of=today).filter(is_active=True))
    out_of_stock = [p for p in products if p.sellable_stock <= 0]
    low_stock = [p for p in products if 0 < p.sellable_stock <= p.reorder_level]

    batches = list(
        Batch.objects.with_quantity()
        .select_related('product', 'supplier')
        .filter(annotated_quantity__gt=0)
        .order_by('expiry_date', 'id')
    )

    expired_batches = []
    expiring_30 = []
    expiring_60 = []
    expiring_90 = []
    total_retail_value = Decimal('0.00')
    total_cost_value = Decimal('0.00')
    total_units = 0

    for b in batches:
        qty = b.quantity
        total_units += qty
        total_retail_value += b.product.selling_price * qty
        total_cost_value += b.cost_price * qty
        bucket = b.expiry_bucket(as_of=today)
        if bucket == 'EXPIRED':
            expired_batches.append(b)
        elif bucket == 'EXPIRING_30':
            expiring_30.append(b)
        elif bucket == 'EXPIRING_60':
            expiring_60.append(b)
        elif bucket == 'EXPIRING_90':
            expiring_90.append(b)

    recent_movements = list(
        StockMovement.objects.select_related('product', 'batch', 'performed_by')[:10]
    )

    # Today's sales summary
    today_sales_agg = StockMovement.objects.filter(
        movement_type=StockMovement.MovementType.SOLD,
        created_at__date=today,
    ).aggregate(
        units=Coalesce(Sum('quantity_delta'), Value(0)),
    )
    today_sold_units = abs(int(today_sales_agg['units'] or 0))

    return {
        'total_products': len(products),
        'total_units': total_units,
        'out_of_stock': out_of_stock,
        'low_stock': low_stock,
        'out_of_stock_count': len(out_of_stock),
        'low_stock_count': len(low_stock),
        'expired_batches': expired_batches,
        'expiring_30': expiring_30,
        'expiring_60': expiring_60,
        'expiring_90': expiring_90,
        'expired_count': len(expired_batches),
        'expiring_30_count': len(expiring_30),
        'expiring_60_count': len(expiring_60),
        'expiring_90_count': len(expiring_90),
        'total_retail_value': total_retail_value,
        'total_cost_value': total_cost_value if user.can_view_costs else None,
        'potential_profit': (total_retail_value - total_cost_value) if user.can_view_costs else None,
        'today_sold_units': today_sold_units,
        'recent_movements': recent_movements,
        'dates': {'today': today, 'in_30': in_30, 'in_60': in_60, 'in_90': in_90},
    }


def get_stock_value_report(*, include_costs=False, category='', as_of=None):
    today = as_of or timezone.localdate()
    qs = (
        Batch.objects.with_quantity()
        .select_related('product', 'supplier')
        .filter(annotated_quantity__gt=0, product__is_active=True)
        .order_by('product__name', 'expiry_date')
    )
    if category:
        qs = qs.filter(product__category=category)

    rows = []
    total_units = 0
    sellable_units = 0
    expired_units = 0
    total_retail = Decimal('0.00')
    total_cost = Decimal('0.00')

    for b in qs:
        qty = b.quantity
        is_exp = b.expiry_date <= today
        retail_val = (b.product.selling_price * qty).quantize(Decimal('0.01'))
        cost_val = (b.cost_price * qty).quantize(Decimal('0.01'))
        profit = (retail_val - cost_val).quantize(Decimal('0.01'))
        margin_pct = (
            ((profit / retail_val) * Decimal('100')).quantize(Decimal('0.1'))
            if retail_val > 0
            else Decimal('0.0')
        )

        total_units += qty
        if is_exp:
            expired_units += qty
        else:
            sellable_units += qty
        total_retail += retail_val
        total_cost += cost_val

        row = {
            'product_id': b.product_id,
            'product': b.product.name,
            'generic_name': b.product.generic_name,
            'category': b.product.category,
            'unit': b.product.get_unit_display(),
            'batch_number': b.batch_number,
            'expiry_date': b.expiry_date,
            'status': 'Expired' if is_exp else 'Sellable',
            'quantity': qty,
            'selling_price': b.product.selling_price,
            'retail_value': retail_val,
        }
        if include_costs:
            row.update({
                'cost_price': b.cost_price,
                'cost_value': cost_val,
                'potential_profit': profit,
                'margin_pct': margin_pct,
            })
        rows.append(row)

    summary = {
        'total_batches': len(rows),
        'total_units': total_units,
        'sellable_units': sellable_units,
        'expired_units': expired_units,
        'total_retail_value': total_retail,
    }
    if include_costs:
        summary['total_cost_value'] = total_cost
        summary['total_potential_profit'] = total_retail - total_cost

    return {'rows': rows, 'summary': summary, 'include_costs': include_costs}


def get_low_stock_report(*, category='', as_of=None):
    today = as_of or timezone.localdate()
    qs = Product.objects.with_stock(as_of=today).filter(is_active=True).order_by('name')
    if category:
        qs = qs.filter(category=category)

    rows = []
    out_count = 0
    low_count = 0

    for p in qs:
        sellable = p.sellable_stock
        total = p.current_stock
        if sellable <= p.reorder_level:
            status = 'Out of Stock' if sellable <= 0 else 'Low Stock'
            if sellable <= 0:
                out_count += 1
            else:
                low_count += 1
            last_batch = p.batches.select_related('supplier').order_by('-created_at').first()
            rows.append({
                'product_id': p.pk,
                'product': p.name,
                'generic_name': p.generic_name,
                'category': p.category,
                'unit': p.get_unit_display(),
                'sellable_stock': sellable,
                'total_stock': total,
                'reorder_level': p.reorder_level,
                'deficit': max(0, p.reorder_level - sellable),
                'status': status,
                'last_supplier': last_batch.supplier.name if (last_batch and last_batch.supplier) else '—',
            })

    rows.sort(key=lambda r: (0 if r['status'] == 'Out of Stock' else 1, -r['deficit'], r['product']))
    return {
        'rows': rows,
        'summary': {
            'total_flagged': len(rows),
            'out_of_stock_count': out_count,
            'low_stock_count': low_count,
        },
    }


def get_expiry_report(*, window_days=90, include_costs=False, bucket_filter='', as_of=None):
    today = as_of or timezone.localdate()
    cutoff = today + timedelta(days=int(window_days))
    qs = (
        Batch.objects.with_quantity()
        .select_related('product', 'supplier')
        .filter(annotated_quantity__gt=0, expiry_date__lte=cutoff)
        .order_by('expiry_date', 'product__name')
    )

    bucket_labels = {
        'EXPIRED': 'Expired',
        'EXPIRING_30': 'Expiring in 30 Days',
        'EXPIRING_60': 'Expiring in 60 Days',
        'EXPIRING_90': 'Expiring in 90 Days',
    }
    counts = {k: 0 for k in bucket_labels}
    rows = []
    retail_at_risk = Decimal('0.00')
    cost_at_risk = Decimal('0.00')

    for b in qs:
        bucket = b.expiry_bucket(as_of=today)
        if bucket == 'OK':
            continue
        counts[bucket] += 1
        if bucket_filter and bucket != bucket_filter:
            continue

        qty = b.quantity
        days_left = b.days_until_expiry(as_of=today)
        retail_val = (b.product.selling_price * qty).quantize(Decimal('0.01'))
        cost_val = (b.cost_price * qty).quantize(Decimal('0.01'))
        retail_at_risk += retail_val
        cost_at_risk += cost_val

        row = {
            'batch_id': b.pk,
            'product_id': b.product_id,
            'product': b.product.name,
            'category': b.product.category,
            'unit': b.product.get_unit_display(),
            'batch_number': b.batch_number,
            'supplier': b.supplier.name if b.supplier else '—',
            'expiry_date': b.expiry_date,
            'days_left': days_left,
            'bucket': bucket,
            'bucket_label': bucket_labels[bucket],
            'quantity': qty,
            'retail_value': retail_val,
        }
        if include_costs:
            row['cost_value'] = cost_val
        rows.append(row)

    summary = {
        'total_batches': len(rows),
        'counts': counts,
        'retail_at_risk': retail_at_risk,
    }
    if include_costs:
        summary['cost_at_risk'] = cost_at_risk

    return {
        'rows': rows,
        'summary': summary,
        'include_costs': include_costs,
        'window_days': int(window_days),
    }


def get_movers_report(*, days=30, category='', as_of=None):
    days = max(1, int(days))
    today = as_of or timezone.localdate()
    start_date = today - timedelta(days=days)

    products_qs = Product.objects.with_stock(as_of=today).filter(is_active=True).order_by('name')
    if category:
        products_qs = products_qs.filter(category=category)

    sales_agg = (
        StockMovement.objects.filter(
            movement_type=StockMovement.MovementType.SOLD,
            created_at__date__gte=start_date,
            created_at__date__lte=today,
        )
        .values('product_id')
        .annotate(
            raw_sold=Coalesce(Sum('quantity_delta'), Value(0)),
            tx_count=Count('id'),
        )
    )
    sales_map = {
        row['product_id']: {
            'units_sold': abs(int(row['raw_sold'] or 0)),
            'tx_count': int(row['tx_count'] or 0),
        }
        for row in sales_agg
    }

    # Compute revenue accurately from individual movements
    sold_movements = StockMovement.objects.filter(
        movement_type=StockMovement.MovementType.SOLD,
        created_at__date__gte=start_date,
        created_at__date__lte=today,
    ).values_list('product_id', 'quantity_delta', 'unit_price')
    rev_map = {}
    for pid, delta, uprice in sold_movements:
        rev_map[pid] = rev_map.get(pid, Decimal('0.00')) + (abs(delta) * uprice)

    rows = []
    positive_sold = [sales_map.get(p.pk, {}).get('units_sold', 0) for p in products_qs]
    non_zero_sorted = sorted([v for v in positive_sold if v > 0])
    fast_threshold = non_zero_sorted[max(0, int(len(non_zero_sorted) * 0.66) - 1)] if non_zero_sorted else 1
    slow_threshold = non_zero_sorted[max(0, int(len(non_zero_sorted) * 0.33) - 1)] if non_zero_sorted else 0

    for p in products_qs:
        stats = sales_map.get(p.pk, {'units_sold': 0, 'tx_count': 0})
        units_sold = stats['units_sold']
        velocity = round(units_sold / days, 2)
        sellable = p.sellable_stock
        days_cover = round(sellable / velocity, 1) if velocity > 0 else None

        if units_sold == 0:
            classification = 'Non-Mover'
        elif units_sold >= fast_threshold and units_sold >= 5:
            classification = 'Fast Mover'
        elif units_sold <= slow_threshold:
            classification = 'Slow Mover'
        else:
            classification = 'Moderate'

        rows.append({
            'product_id': p.pk,
            'product': p.name,
            'generic_name': p.generic_name,
            'category': p.category,
            'unit': p.get_unit_display(),
            'units_sold': units_sold,
            'tx_count': stats['tx_count'],
            'revenue': rev_map.get(p.pk, Decimal('0.00')).quantize(Decimal('0.01')),
            'daily_velocity': velocity,
            'sellable_stock': sellable,
            'days_of_cover': days_cover,
            'classification': classification,
        })

    rows.sort(key=lambda r: (-r['units_sold'], r['product']))
    return {
        'rows': rows,
        'days': days,
        'start_date': start_date,
        'end_date': today,
        'summary': {
            'total_units_sold': sum(r['units_sold'] for r in rows),
            'total_revenue': sum((r['revenue'] for r in rows), Decimal('0.00')),
            'fast_count': sum(1 for r in rows if r['classification'] == 'Fast Mover'),
            'slow_count': sum(1 for r in rows if r['classification'] in ('Slow Mover', 'Non-Mover')),
        },
    }


def get_movement_history_report(*, product_id=None, movement_type='', user_id=None, date_from=None, date_to=None):
    qs = StockMovement.objects.select_related('product', 'batch', 'performed_by').order_by('-created_at', '-id')
    if product_id:
        qs = qs.filter(product_id=product_id)
    if movement_type:
        qs = qs.filter(movement_type=movement_type)
    if user_id:
        qs = qs.filter(performed_by_id=user_id)
    if date_from:
        qs = qs.filter(created_at__date__gte=date_from)
    if date_to:
        qs = qs.filter(created_at__date__lte=date_to)

    movements = list(qs[:500])
    rows = [
        {
            'id': m.pk,
            'created_at': m.created_at,
            'product_id': m.product_id,
            'product': m.product.name,
            'unit': m.product.get_unit_display(),
            'batch_number': m.batch.batch_number,
            'expiry_date': m.batch.expiry_date,
            'movement_type': m.movement_type,
            'movement_label': m.get_movement_type_display(),
            'quantity_delta': m.quantity_delta,
            'unit_price': m.unit_price,
            'reason': m.reason,
            'reference': m.reference,
            'performed_by': m.performed_by.name,
        }
        for m in movements
    ]

    net_delta = sum(r['quantity_delta'] for r in rows)
    return {
        'rows': rows,
        'summary': {
            'count': len(rows),
            'net_delta': net_delta,
            'total_in': sum(r['quantity_delta'] for r in rows if r['quantity_delta'] > 0),
            'total_out': abs(sum(r['quantity_delta'] for r in rows if r['quantity_delta'] < 0)),
        },
    }
