from decimal import Decimal

from django.db import transaction
from django.db.models import Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import (
    AuditLog,
    Batch,
    Product,
    StockMovement,
    StockTake,
    StockTakeLine,
)


class InventoryError(Exception):
    """Domain exception for invalid inventory operations."""


class InsufficientStockError(InventoryError):
    """Raised when sellable non-expired stock is below requested quantity."""


def get_client_ip(request):
    if not request:
        return None
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def record_audit(*, actor, action, entity_type, entity_id='', summary='', changes=None, ip_address=None):
    return AuditLog.objects.create(
        actor=actor if (actor and getattr(actor, 'is_authenticated', True)) else None,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else '',
        summary=summary[:255],
        changes=changes or {},
        ip_address=ip_address,
    )


def snapshot_fields(obj, field_names):
    data = {}
    for f in field_names:
        val = getattr(obj, f)
        if isinstance(val, Decimal):
            val = str(val)
        elif hasattr(val, 'isoformat'):
            val = val.isoformat()
        data[f] = val
    return data


def diff_snapshots(before, after):
    diffs = {}
    for key, old_val in before.items():
        new_val = after.get(key)
        if old_val != new_val:
            diffs[key] = {'old': old_val, 'new': new_val}
    return diffs


def _batch_quantities_map(batch_ids):
    if not batch_ids:
        return {}
    rows = (
        StockMovement.objects.filter(batch_id__in=batch_ids)
        .values('batch_id')
        .annotate(total=Coalesce(Sum('quantity_delta'), Value(0)))
    )
    return {r['batch_id']: int(r['total']) for r in rows}


def receive_stock(
    *,
    product,
    supplier,
    batch_number,
    expiry_date,
    quantity,
    cost_price,
    user,
    reference='',
    notes='',
    allow_expired=False,
    ip_address=None,
):
    batch_number = (batch_number or '').strip()
    if not batch_number:
        raise InventoryError('Batch number is required.')
    if quantity is None or int(quantity) <= 0:
        raise InventoryError('Received quantity must be greater than zero.')
    quantity = int(quantity)

    cost_price = Decimal(cost_price if cost_price is not None else '0.00')
    if cost_price < Decimal('0.00'):
        raise InventoryError('Cost price cannot be negative.')

    today = timezone.localdate()
    if not allow_expired and expiry_date <= today:
        raise InventoryError('Cannot receive stock with an expiry date today or in the past.')

    with transaction.atomic():
        batch = Batch.objects.select_for_update().filter(
            product=product,
            batch_number=batch_number,
        ).first()

        created_batch = False
        if batch:
            if batch.expiry_date != expiry_date:
                raise InventoryError(
                    f'Batch "{batch_number}" already exists for {product.name} with expiry {batch.expiry_date}. '
                    f'Use a distinct batch number for expiry {expiry_date}.'
                )
            changes = {}
            if supplier and batch.supplier_id != supplier.id:
                changes['supplier'] = {
                    'old': batch.supplier.name if batch.supplier else None,
                    'new': supplier.name,
                }
                batch.supplier = supplier
            if cost_price != batch.cost_price:
                changes['cost_price'] = {'old': str(batch.cost_price), 'new': str(cost_price)}
                batch.cost_price = cost_price
            if changes:
                batch.save()
        else:
            batch = Batch.objects.create(
                product=product,
                supplier=supplier,
                batch_number=batch_number,
                expiry_date=expiry_date,
                cost_price=cost_price,
            )
            created_batch = True

        reason = (notes or '').strip() or (
            f'Received from {supplier.name}' if supplier else 'Stock delivery received'
        )
        movement = StockMovement.objects.create(
            product=product,
            batch=batch,
            movement_type=StockMovement.MovementType.RECEIVED,
            quantity_delta=quantity,
            unit_price=cost_price,
            reason=reason,
            reference=(reference or '').strip(),
            performed_by=user,
        )

        record_audit(
            actor=user,
            action='STOCK_RECEIVE',
            entity_type='Batch',
            entity_id=batch.pk,
            summary=f'Received +{quantity} {product.unit}(s) of {product.name} (Batch {batch.batch_number})',
            changes={
                'batch_created': created_batch,
                'batch_number': batch.batch_number,
                'expiry_date': batch.expiry_date.isoformat(),
                'quantity_received': quantity,
                'cost_price': str(cost_price),
                'supplier': supplier.name if supplier else None,
                'reference': movement.reference,
            },
            ip_address=ip_address,
        )
        return batch, movement


def preview_fefo_allocation(product, quantity, as_of=None):
    """Return FEFO allocation plan without modifying database state."""
    if quantity <= 0:
        return {'allocations': [], 'shortfall': 0, 'total_available': product.sellable_stock}

    today = as_of or timezone.localdate()
    batches = list(Batch.objects.fefo_available(as_of=today).filter(product=product))
    remaining = int(quantity)
    allocations = []
    total_available = 0

    for batch in batches:
        avail = batch.quantity
        total_available += avail
        if remaining > 0 and avail > 0:
            take = min(avail, remaining)
            allocations.append({
                'batch_id': batch.pk,
                'batch_number': batch.batch_number,
                'expiry_date': batch.expiry_date.isoformat(),
                'days_left': batch.days_until_expiry(as_of=today),
                'available': avail,
                'take': take,
            })
            remaining -= take

    return {
        'allocations': allocations,
        'shortfall': remaining,
        'total_available': total_available,
    }


def sell_product_fefo(
    *,
    product,
    quantity,
    user,
    reference='',
    notes='',
    as_of=None,
    ip_address=None,
):
    """Deduct stock from non-expired batches using First Expired, First Out (FEFO)."""
    if quantity is None or int(quantity) <= 0:
        raise InventoryError('Sale quantity must be greater than zero.')
    quantity = int(quantity)
    today = as_of or timezone.localdate()

    with transaction.atomic():
        Product.objects.select_for_update().get(pk=product.pk)
        batches = list(
            Batch.objects.select_for_update()
            .filter(product=product, expiry_date__gt=today)
            .order_by('expiry_date', 'created_at', 'id')
        )
        qty_map = _batch_quantities_map([b.pk for b in batches])

        remaining = quantity
        plan = []
        total_available = 0
        for batch in batches:
            avail = qty_map.get(batch.pk, 0)
            if avail <= 0:
                continue
            total_available += avail
            if remaining > 0:
                take = min(avail, remaining)
                plan.append((batch, take))
                remaining -= take

        if remaining > 0:
            raise InsufficientStockError(
                f'Insufficient sellable stock for {product.name}. '
                f'Requested {quantity}, available non-expired stock is {total_available}.'
            )

        movements = []
        batch_breakdown = []
        for batch, take in plan:
            mv = StockMovement.objects.create(
                product=product,
                batch=batch,
                movement_type=StockMovement.MovementType.SOLD,
                quantity_delta=-take,
                unit_price=product.selling_price,
                reason=(notes or '').strip() or 'Dispensed / Sold',
                reference=(reference or '').strip(),
                performed_by=user,
            )
            movements.append(mv)
            batch_breakdown.append({
                'batch_number': batch.batch_number,
                'expiry_date': batch.expiry_date.isoformat(),
                'quantity': take,
            })

        record_audit(
            actor=user,
            action='SALE',
            entity_type='Product',
            entity_id=product.pk,
            summary=f'Sold {quantity} {product.unit}(s) of {product.name} (oldest expiry first)',
            changes={
                'quantity_sold': quantity,
                'unit_selling_price': str(product.selling_price),
                'reference': (reference or '').strip(),
                'batches': batch_breakdown,
            },
            ip_address=ip_address,
        )
        return movements


def sell_cart_fefo(*, items, user, reference='', notes='', ip_address=None):
    """Atomically execute FEFO sale across multiple (product, quantity) items."""
    if not items:
        raise InventoryError('Add at least one item to complete a sale.')

    aggregated = {}
    for product, qty in items:
        if qty <= 0:
            raise InventoryError(f'Quantity for {product.name} must be positive.')
        aggregated[product.pk] = (product, aggregated.get(product.pk, (product, 0))[1] + int(qty))

    all_movements = []
    with transaction.atomic():
        for product, qty in aggregated.values():
            mvs = sell_product_fefo(
                product=product,
                quantity=qty,
                user=user,
                reference=reference,
                notes=notes,
                ip_address=ip_address,
            )
            all_movements.extend(mvs)
    return all_movements


ADJUSTMENT_REASONS = [
    ('Damage', 'Damage'),
    ('Theft', 'Theft / Shrinkage'),
    ('Count Correction', 'Count Correction'),
    ('Breakage / Spillage', 'Breakage / Spillage'),
    ('Other', 'Other'),
]


def adjust_stock(
    *,
    batch,
    quantity_delta,
    reason_category,
    reason_detail='',
    user,
    reference='',
    ip_address=None,
):
    if quantity_delta is None or int(quantity_delta) == 0:
        raise InventoryError('Adjustment quantity change cannot be zero.')
    quantity_delta = int(quantity_delta)

    reason_category = (reason_category or '').strip()
    reason_detail = (reason_detail or '').strip()
    if not reason_category:
        raise InventoryError('Adjustment reason is required.')
    full_reason = f'{reason_category}: {reason_detail}' if reason_detail else reason_category

    with transaction.atomic():
        locked_batch = Batch.objects.select_for_update().select_related('product').get(pk=batch.pk)
        current_qty = locked_batch.quantity
        new_qty = current_qty + quantity_delta
        if new_qty < 0:
            raise InventoryError(
                f'Adjustment would result in negative stock ({new_qty}) for '
                f'{locked_batch.product.name} batch {locked_batch.batch_number} (current: {current_qty}).'
            )

        movement = StockMovement.objects.create(
            product=locked_batch.product,
            batch=locked_batch,
            movement_type=StockMovement.MovementType.ADJUSTED,
            quantity_delta=quantity_delta,
            unit_price=locked_batch.cost_price,
            reason=full_reason,
            reference=(reference or '').strip(),
            performed_by=user,
        )

        record_audit(
            actor=user,
            action='ADJUSTMENT',
            entity_type='Batch',
            entity_id=locked_batch.pk,
            summary=(
                f'Adjusted {locked_batch.product.name} (Batch {locked_batch.batch_number}) '
                f'by {quantity_delta:+d} ({reason_category})'
            ),
            changes={
                'previous_quantity': current_qty,
                'quantity_delta': quantity_delta,
                'new_quantity': new_qty,
                'reason': full_reason,
            },
            ip_address=ip_address,
        )
        return movement


def write_off_expired_batch(*, batch, user, notes='', ip_address=None):
    today = timezone.localdate()
    with transaction.atomic():
        locked_batch = Batch.objects.select_for_update().select_related('product').get(pk=batch.pk)
        if locked_batch.expiry_date > today:
            raise InventoryError('Only expired batches (expiry date today or earlier) can be written off as expired.')
        current_qty = locked_batch.quantity
        if current_qty <= 0:
            raise InventoryError('This expired batch already has zero quantity.')

        movement = StockMovement.objects.create(
            product=locked_batch.product,
            batch=locked_batch,
            movement_type=StockMovement.MovementType.EXPIRED,
            quantity_delta=-current_qty,
            unit_price=locked_batch.cost_price,
            reason=(notes or '').strip() or f'Expired on {locked_batch.expiry_date.isoformat()} write-off',
            performed_by=user,
        )

        record_audit(
            actor=user,
            action='EXPIRY_WRITEOFF',
            entity_type='Batch',
            entity_id=locked_batch.pk,
            summary=f'Wrote off {current_qty} expired units of {locked_batch.product.name} (Batch {locked_batch.batch_number})',
            changes={
                'quantity_written_off': current_qty,
                'expiry_date': locked_batch.expiry_date.isoformat(),
                'cost_loss': str(locked_batch.cost_price * current_qty),
            },
            ip_address=ip_address,
        )
        return movement


def return_stock(*, batch, quantity, direction, reason, user, reference='', ip_address=None):
    """Record a customer return (+qty) or return to supplier (-qty)."""
    if quantity is None or int(quantity) <= 0:
        raise InventoryError('Return quantity must be positive.')
    quantity = int(quantity)
    reason = (reason or '').strip()
    if not reason:
        raise InventoryError('A reason is required for stock returns.')
    if direction not in ('CUSTOMER_RETURN', 'SUPPLIER_RETURN'):
        raise InventoryError('Invalid return direction.')

    delta = quantity if direction == 'CUSTOMER_RETURN' else -quantity

    with transaction.atomic():
        locked_batch = Batch.objects.select_for_update().select_related('product').get(pk=batch.pk)
        current_qty = locked_batch.quantity
        if current_qty + delta < 0:
            raise InventoryError(
                f'Cannot return {quantity} to supplier; only {current_qty} available in batch {locked_batch.batch_number}.'
            )

        unit_price = (
            locked_batch.product.selling_price
            if direction == 'CUSTOMER_RETURN'
            else locked_batch.cost_price
        )
        label = 'Customer Return' if direction == 'CUSTOMER_RETURN' else 'Supplier Return'
        movement = StockMovement.objects.create(
            product=locked_batch.product,
            batch=locked_batch,
            movement_type=StockMovement.MovementType.RETURNED,
            quantity_delta=delta,
            unit_price=unit_price,
            reason=f'{label}: {reason}',
            reference=(reference or '').strip(),
            performed_by=user,
        )
        record_audit(
            actor=user,
            action='STOCK_RETURN',
            entity_type='Batch',
            entity_id=locked_batch.pk,
            summary=f'{label} {delta:+d} {locked_batch.product.name} (Batch {locked_batch.batch_number})',
            changes={'direction': direction, 'quantity_delta': delta, 'reason': reason},
            ip_address=ip_address,
        )
        return movement


def create_stock_take(*, title, user, notes='', category='', include_zero=False, ip_address=None):
    title = (title or '').strip()
    if not title:
        raise InventoryError('Stock take title is required.')

    with transaction.atomic():
        stock_take = StockTake.objects.create(
            title=title,
            notes=(notes or '').strip(),
            conducted_by=user,
        )
        batches_qs = Batch.objects.with_quantity().select_related('product').filter(product__is_active=True)
        if category:
            batches_qs = batches_qs.filter(product__category=category)
        batches_qs = batches_qs.order_by('product__name', 'expiry_date', 'id')

        lines = []
        for batch in batches_qs:
            qty = batch.quantity
            if not include_zero and qty == 0:
                continue
            lines.append(
                StockTakeLine(
                    stock_take=stock_take,
                    batch=batch,
                    system_quantity=qty,
                    physical_quantity=qty,
                )
            )
        StockTakeLine.objects.bulk_create(lines)

        record_audit(
            actor=user,
            action='STOCK_TAKE_START',
            entity_type='StockTake',
            entity_id=stock_take.pk,
            summary=f'Started stock take "{stock_take.title}" with {len(lines)} batch lines',
            changes={'line_count': len(lines), 'category': category or 'All'},
            ip_address=ip_address,
        )
        return stock_take


def finalize_stock_take(*, stock_take, counts_by_line_id, reasons_by_line_id=None, user, ip_address=None):
    reasons_by_line_id = reasons_by_line_id or {}
    with transaction.atomic():
        locked_st = StockTake.objects.select_for_update().get(pk=stock_take.pk)
        if locked_st.status == StockTake.Status.COMPLETED:
            raise InventoryError('This stock take is already completed.')

        lines = list(
            locked_st.lines.select_related('batch', 'batch__product').order_by('id')
        )
        adjustments_posted = 0

        for line in lines:
            if line.pk not in counts_by_line_id:
                raise InventoryError(f'Missing physical count for {line.batch.product.name} ({line.batch.batch_number}).')
            physical_qty = int(counts_by_line_id[line.pk])
            if physical_qty < 0:
                raise InventoryError('Physical count cannot be negative.')

            locked_batch = Batch.objects.select_for_update().get(pk=line.batch_id)
            live_system_qty = locked_batch.quantity
            line.system_quantity = live_system_qty
            line.physical_quantity = physical_qty
            line_reason = (reasons_by_line_id.get(line.pk) or '').strip()
            line.reason = line_reason

            variance = physical_qty - live_system_qty
            if variance != 0:
                reason_text = f'Count Correction (Stock Take {locked_st.pk})'
                if line_reason:
                    reason_text = f'{reason_text}: {line_reason}'
                mv = StockMovement.objects.create(
                    product=locked_batch.product,
                    batch=locked_batch,
                    movement_type=StockMovement.MovementType.ADJUSTED,
                    quantity_delta=variance,
                    unit_price=locked_batch.cost_price,
                    reason=reason_text,
                    reference=f'ST-{locked_st.pk}',
                    performed_by=user,
                )
                line.adjustment_movement = mv
                adjustments_posted += 1

            line.save()

        locked_st.status = StockTake.Status.COMPLETED
        locked_st.completed_at = timezone.now()
        locked_st.save()

        record_audit(
            actor=user,
            action='STOCK_TAKE_COMPLETE',
            entity_type='StockTake',
            entity_id=locked_st.pk,
            summary=f'Completed stock take "{locked_st.title}" ({adjustments_posted} variance adjustments posted)',
            changes={'adjustments_posted': adjustments_posted},
            ip_address=ip_address,
        )
        return locked_st
