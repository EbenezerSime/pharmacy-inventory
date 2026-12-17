import hmac
import json
from datetime import date, datetime
from decimal import Decimal
import urllib.error
import urllib.parse
import urllib.request
import uuid

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from .models import (
    AuditLog,
    Batch,
    Product,
    StockMovement,
    StockTake,
    StockTakeLine,
    Supplier,
    SyncState,
    User,
)


def _dt_to_iso(dt):
    if dt is None:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt.isoformat()


def _parse_dt(value):
    if not value:
        return None
    dt = parse_datetime(value)
    if dt is None:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def _parse_date(value):
    if not value:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return parse_date(str(value))


def verify_sync_token(request) -> tuple[bool, int, str]:
    """Validate Bearer token for server-to-server sync API requests."""
    expected = (getattr(settings, 'SYNC_API_TOKEN', '') or '').strip()
    if not expected:
        expected = (SyncState.get_solo().api_token or '').strip()
    if not expected:
        return False, 503, 'SYNC_API_TOKEN is not configured on this server.'

    auth_header = request.headers.get('Authorization', '')
    if not auth_header.startswith('Bearer '):
        return False, 403, 'Missing Bearer authorization header.'

    provided = auth_header[7:].strip()
    if not hmac.compare_digest(provided, expected):
        return False, 403, 'Invalid sync token.'

    return True, 200, 'OK'


def export_changes(since=None) -> dict:
    """Serialize records created/updated since `since` for server-to-server sync."""
    since_dt = _parse_dt(since) if isinstance(since, str) else since

    users_qs = User.objects.all().order_by('id')
    suppliers_qs = Supplier.objects.all().order_by('id')
    products_qs = Product.objects.all().order_by('id')
    batches_qs = Batch.objects.select_related('product', 'supplier').order_by('id')
    movements_qs = StockMovement.objects.select_related('product', 'batch', 'performed_by').order_by('created_at', 'id')
    takes_qs = StockTake.objects.select_related('conducted_by').order_by('id')
    lines_qs = StockTakeLine.objects.select_related(
        'stock_take', 'batch', 'adjustment_movement'
    ).order_by('id')
    audits_qs = AuditLog.objects.select_related('actor').order_by('created_at', 'id')

    if since_dt is not None:
        users_qs = users_qs.filter(updated_at__gte=since_dt)
        suppliers_qs = suppliers_qs.filter(updated_at__gte=since_dt)
        products_qs = products_qs.filter(updated_at__gte=since_dt)
        batches_qs = batches_qs.filter(updated_at__gte=since_dt)
        movements_qs = movements_qs.filter(created_at__gte=since_dt)
        takes_qs = takes_qs.filter(updated_at__gte=since_dt)
        lines_qs = lines_qs.filter(updated_at__gte=since_dt)
        audits_qs = audits_qs.filter(created_at__gte=since_dt)

        # Ensure incremental payloads remain self-contained by including referenced parents.
        ref_batch_ids = set(movements_qs.values_list('batch_id', flat=True)) | set(
            lines_qs.values_list('batch_id', flat=True)
        )
        if ref_batch_ids:
            batches_qs = (
                Batch.objects.filter(id__in=set(batches_qs.values_list('id', flat=True)) | ref_batch_ids)
                .select_related('product', 'supplier')
                .order_by('id')
            )

        ref_product_ids = set(batches_qs.values_list('product_id', flat=True)) | set(
            movements_qs.values_list('product_id', flat=True)
        )
        if ref_product_ids:
            products_qs = Product.objects.filter(
                id__in=set(products_qs.values_list('id', flat=True)) | ref_product_ids
            ).order_by('id')

        ref_supplier_ids = {
            sid for sid in batches_qs.values_list('supplier_id', flat=True) if sid is not None
        }
        if ref_supplier_ids:
            suppliers_qs = Supplier.objects.filter(
                id__in=set(suppliers_qs.values_list('id', flat=True)) | ref_supplier_ids
            ).order_by('id')

        ref_user_ids = (
            set(movements_qs.values_list('performed_by_id', flat=True))
            | set(takes_qs.values_list('conducted_by_id', flat=True))
            | {aid for aid in audits_qs.values_list('actor_id', flat=True) if aid is not None}
        )
        if ref_user_ids:
            users_qs = User.objects.filter(
                id__in=set(users_qs.values_list('id', flat=True)) | ref_user_ids
            ).order_by('id')

    return {
        'server_time': _dt_to_iso(timezone.now()),
        'node_name': getattr(settings, 'SYNC_NODE_NAME', 'pharmacy-node'),
        'users': [
            {
                'sync_id': str(u.sync_id),
                'name': u.name,
                'email': u.email,
                'phone': u.phone,
                'role': u.role,
                'is_active': u.is_active,
                'is_staff': u.is_staff,
                'is_superuser': u.is_superuser,
                'password': u.password,
                'date_joined': _dt_to_iso(u.date_joined),
                'updated_at': _dt_to_iso(u.updated_at),
            }
            for u in users_qs
        ],
        'suppliers': [
            {
                'sync_id': str(s.sync_id),
                'name': s.name,
                'contact': s.contact,
                'terms': s.terms,
                'is_active': s.is_active,
                'created_at': _dt_to_iso(s.created_at),
                'updated_at': _dt_to_iso(s.updated_at),
            }
            for s in suppliers_qs
        ],
        'products': [
            {
                'sync_id': str(p.sync_id),
                'name': p.name,
                'generic_name': p.generic_name,
                'category': p.category,
                'unit': p.unit,
                'barcode': p.barcode,
                'reorder_level': p.reorder_level,
                'selling_price': str(p.selling_price),
                'is_active': p.is_active,
                'created_at': _dt_to_iso(p.created_at),
                'updated_at': _dt_to_iso(p.updated_at),
            }
            for p in products_qs
        ],
        'batches': [
            {
                'sync_id': str(b.sync_id),
                'product_sync_id': str(b.product.sync_id),
                'supplier_sync_id': str(b.supplier.sync_id) if b.supplier_id else None,
                'batch_number': b.batch_number,
                'expiry_date': b.expiry_date.isoformat(),
                'cost_price': str(b.cost_price),
                'created_at': _dt_to_iso(b.created_at),
                'updated_at': _dt_to_iso(b.updated_at),
            }
            for b in batches_qs
        ],
        'stock_movements': [
            {
                'sync_id': str(m.sync_id),
                'product_sync_id': str(m.product.sync_id),
                'batch_sync_id': str(m.batch.sync_id),
                'movement_type': m.movement_type,
                'quantity_delta': m.quantity_delta,
                'unit_price': str(m.unit_price),
                'reason': m.reason,
                'reference': m.reference,
                'performed_by_sync_id': str(m.performed_by.sync_id),
                'created_at': _dt_to_iso(m.created_at),
            }
            for m in movements_qs
        ],
        'stock_takes': [
            {
                'sync_id': str(st.sync_id),
                'title': st.title,
                'status': st.status,
                'notes': st.notes,
                'conducted_by_sync_id': str(st.conducted_by.sync_id),
                'created_at': _dt_to_iso(st.created_at),
                'completed_at': _dt_to_iso(st.completed_at),
                'updated_at': _dt_to_iso(st.updated_at),
            }
            for st in takes_qs
        ],
        'stock_take_lines': [
            {
                'sync_id': str(line.sync_id),
                'stock_take_sync_id': str(line.stock_take.sync_id),
                'batch_sync_id': str(line.batch.sync_id),
                'system_quantity': line.system_quantity,
                'physical_quantity': line.physical_quantity,
                'reason': line.reason,
                'adjustment_movement_sync_id': (
                    str(line.adjustment_movement.sync_id)
                    if line.adjustment_movement_id
                    else None
                ),
                'updated_at': _dt_to_iso(line.updated_at),
            }
            for line in lines_qs
        ],
        'audit_logs': [
            {
                'sync_id': str(a.sync_id),
                'actor_sync_id': str(a.actor.sync_id) if a.actor_id else None,
                'action': a.action,
                'entity_type': a.entity_type,
                'entity_id': a.entity_id,
                'summary': a.summary,
                'changes': a.changes,
                'ip_address': a.ip_address,
                'created_at': _dt_to_iso(a.created_at),
            }
            for a in audits_qs
        ],
    }


def _should_apply_update(local_updated_at, remote_updated_at) -> bool:
    if remote_updated_at is None or local_updated_at is None:
        return True
    return remote_updated_at > local_updated_at


@transaction.atomic
def apply_changes(payload: dict) -> dict:
    """Idempotently apply exported records from a peer node into the local database."""
    stats = {
        'users': {'created': 0, 'updated': 0, 'skipped': 0},
        'suppliers': {'created': 0, 'updated': 0, 'skipped': 0},
        'products': {'created': 0, 'updated': 0, 'skipped': 0},
        'batches': {'created': 0, 'updated': 0, 'skipped': 0},
        'stock_movements': {'created': 0, 'skipped': 0},
        'stock_takes': {'created': 0, 'updated': 0, 'skipped': 0},
        'stock_take_lines': {'created': 0, 'updated': 0, 'skipped': 0},
        'audit_logs': {'created': 0, 'skipped': 0},
    }

    user_map: dict[str, User] = {}
    supplier_map: dict[str, Supplier] = {}
    product_map: dict[str, Product] = {}
    batch_map: dict[str, Batch] = {}
    movement_map: dict[str, StockMovement] = {}
    take_map: dict[str, StockTake] = {}

    def resolve_user(sync_id_str):
        if not sync_id_str:
            return None
        if sync_id_str in user_map:
            return user_map[sync_id_str]
        u = User.objects.filter(sync_id=uuid.UUID(sync_id_str)).first()
        if u:
            user_map[sync_id_str] = u
        return u

    def resolve_supplier(sync_id_str):
        if not sync_id_str:
            return None
        if sync_id_str in supplier_map:
            return supplier_map[sync_id_str]
        s = Supplier.objects.filter(sync_id=uuid.UUID(sync_id_str)).first()
        if s:
            supplier_map[sync_id_str] = s
        return s

    def resolve_product(sync_id_str):
        if not sync_id_str:
            return None
        if sync_id_str in product_map:
            return product_map[sync_id_str]
        p = Product.objects.filter(sync_id=uuid.UUID(sync_id_str)).first()
        if p:
            product_map[sync_id_str] = p
        return p

    def resolve_batch(sync_id_str):
        if not sync_id_str:
            return None
        if sync_id_str in batch_map:
            return batch_map[sync_id_str]
        b = Batch.objects.filter(sync_id=uuid.UUID(sync_id_str)).first()
        if b:
            batch_map[sync_id_str] = b
        return b

    # 1. Users
    for item in payload.get('users', []):
        sid = item['sync_id']
        sid_uuid = uuid.UUID(sid)
        email = item.get('email') or None
        phone = item.get('phone') or None
        remote_updated = _parse_dt(item.get('updated_at'))

        user = User.objects.filter(sync_id=sid_uuid).first()
        if user is None and email:
            user = User.objects.filter(email=email).first()
        if user is None and phone:
            user = User.objects.filter(phone=phone).first()

        if user is None:
            user = User(
                sync_id=sid_uuid,
                name=item['name'],
                email=email,
                phone=phone,
                role=item['role'],
                is_active=item.get('is_active', True),
                is_staff=item.get('is_staff', False),
                is_superuser=item.get('is_superuser', False),
                password=item['password'],
                date_joined=_parse_dt(item.get('date_joined')) or timezone.now(),
            )
            user.save()
            stats['users']['created'] += 1
        elif _should_apply_update(user.updated_at, remote_updated):
            user.name = item['name']
            user.email = email
            user.phone = phone
            user.role = item['role']
            user.is_active = item.get('is_active', True)
            user.is_staff = item.get('is_staff', False)
            user.is_superuser = item.get('is_superuser', False)
            if item.get('password'):
                user.password = item['password']
            user.save()
            stats['users']['updated'] += 1
        else:
            stats['users']['skipped'] += 1
        user_map[sid] = user

    # 2. Suppliers
    for item in payload.get('suppliers', []):
        sid = item['sync_id']
        sid_uuid = uuid.UUID(sid)
        remote_updated = _parse_dt(item.get('updated_at'))

        supplier = Supplier.objects.filter(sync_id=sid_uuid).first()
        if supplier is None:
            supplier = Supplier.objects.filter(name=item['name']).first()

        if supplier is None:
            supplier = Supplier.objects.create(
                sync_id=sid_uuid,
                name=item['name'],
                contact=item['contact'],
                terms=item.get('terms', ''),
                is_active=item.get('is_active', True),
            )
            stats['suppliers']['created'] += 1
        elif _should_apply_update(supplier.updated_at, remote_updated):
            supplier.name = item['name']
            supplier.contact = item['contact']
            supplier.terms = item.get('terms', '')
            supplier.is_active = item.get('is_active', True)
            supplier.save()
            stats['suppliers']['updated'] += 1
        else:
            stats['suppliers']['skipped'] += 1
        supplier_map[sid] = supplier

    # 3. Products
    for item in payload.get('products', []):
        sid = item['sync_id']
        sid_uuid = uuid.UUID(sid)
        barcode = item.get('barcode') or None
        remote_updated = _parse_dt(item.get('updated_at'))

        product = Product.objects.filter(sync_id=sid_uuid).first()
        if product is None and barcode:
            product = Product.objects.filter(barcode=barcode).first()

        if product is None:
            product = Product.objects.create(
                sync_id=sid_uuid,
                name=item['name'],
                generic_name=item.get('generic_name', ''),
                category=item['category'],
                unit=item['unit'],
                barcode=barcode,
                reorder_level=int(item['reorder_level']),
                selling_price=Decimal(item['selling_price']),
                is_active=item.get('is_active', True),
            )
            stats['products']['created'] += 1
        elif _should_apply_update(product.updated_at, remote_updated):
            product.name = item['name']
            product.generic_name = item.get('generic_name', '')
            product.category = item['category']
            product.unit = item['unit']
            product.barcode = barcode
            product.reorder_level = int(item['reorder_level'])
            product.selling_price = Decimal(item['selling_price'])
            product.is_active = item.get('is_active', True)
            product.save()
            stats['products']['updated'] += 1
        else:
            stats['products']['skipped'] += 1
        product_map[sid] = product

    # 4. Batches
    for item in payload.get('batches', []):
        sid = item['sync_id']
        sid_uuid = uuid.UUID(sid)
        product = resolve_product(item['product_sync_id'])
        if product is None:
            stats['batches']['skipped'] += 1
            continue
        supplier = resolve_supplier(item.get('supplier_sync_id'))
        remote_updated = _parse_dt(item.get('updated_at'))

        batch = Batch.objects.filter(sync_id=sid_uuid).first()
        if batch is None:
            batch = Batch.objects.filter(
                product=product,
                batch_number=item['batch_number'],
            ).first()

        if batch is None:
            batch = Batch.objects.create(
                sync_id=sid_uuid,
                product=product,
                supplier=supplier,
                batch_number=item['batch_number'],
                expiry_date=_parse_date(item['expiry_date']),
                cost_price=Decimal(item['cost_price']),
            )
            stats['batches']['created'] += 1
        elif _should_apply_update(batch.updated_at, remote_updated):
            batch.supplier = supplier
            batch.expiry_date = _parse_date(item['expiry_date'])
            batch.cost_price = Decimal(item['cost_price'])
            batch.save()
            stats['batches']['updated'] += 1
        else:
            stats['batches']['skipped'] += 1
        batch_map[sid] = batch

    # 5. StockMovements (append-only immutable ledger, deduplicated strictly by sync_id)
    for item in payload.get('stock_movements', []):
        sid = item['sync_id']
        sid_uuid = uuid.UUID(sid)
        existing = StockMovement.objects.filter(sync_id=sid_uuid).first()
        if existing is not None:
            movement_map[sid] = existing
            stats['stock_movements']['skipped'] += 1
            continue

        product = resolve_product(item['product_sync_id'])
        batch = resolve_batch(item['batch_sync_id'])
        performer = resolve_user(item.get('performed_by_sync_id')) or User.objects.order_by('id').first()
        if product is None or batch is None or performer is None:
            stats['stock_movements']['skipped'] += 1
            continue

        movement = StockMovement(
            sync_id=sid_uuid,
            product=product,
            batch=batch,
            movement_type=item['movement_type'],
            quantity_delta=int(item['quantity_delta']),
            unit_price=Decimal(item.get('unit_price', '0.00')),
            reason=item.get('reason', ''),
            reference=item.get('reference', ''),
            performed_by=performer,
            created_at=_parse_dt(item.get('created_at')) or timezone.now(),
        )
        movement.save()
        movement_map[sid] = movement
        stats['stock_movements']['created'] += 1

    # 6. StockTakes
    for item in payload.get('stock_takes', []):
        sid = item['sync_id']
        sid_uuid = uuid.UUID(sid)
        conductor = resolve_user(item.get('conducted_by_sync_id')) or User.objects.order_by('id').first()
        if conductor is None:
            stats['stock_takes']['skipped'] += 1
            continue
        remote_updated = _parse_dt(item.get('updated_at'))

        take = StockTake.objects.filter(sync_id=sid_uuid).first()
        if take is None:
            take = StockTake.objects.create(
                sync_id=sid_uuid,
                title=item['title'],
                status=item['status'],
                notes=item.get('notes', ''),
                conducted_by=conductor,
                completed_at=_parse_dt(item.get('completed_at')),
            )
            stats['stock_takes']['created'] += 1
        elif _should_apply_update(take.updated_at, remote_updated):
            take.title = item['title']
            take.status = item['status']
            take.notes = item.get('notes', '')
            take.completed_at = _parse_dt(item.get('completed_at'))
            take.save()
            stats['stock_takes']['updated'] += 1
        else:
            stats['stock_takes']['skipped'] += 1
        take_map[sid] = take

    # 7. StockTakeLines
    for item in payload.get('stock_take_lines', []):
        sid = item['sync_id']
        sid_uuid = uuid.UUID(sid)
        take = take_map.get(item['stock_take_sync_id']) or StockTake.objects.filter(
            sync_id=uuid.UUID(item['stock_take_sync_id'])
        ).first()
        batch = resolve_batch(item['batch_sync_id'])
        if take is None or batch is None:
            stats['stock_take_lines']['skipped'] += 1
            continue

        adj_sid = item.get('adjustment_movement_sync_id')
        adj_movement = None
        if adj_sid:
            adj_movement = movement_map.get(adj_sid) or StockMovement.objects.filter(
                sync_id=uuid.UUID(adj_sid)
            ).first()

        remote_updated = _parse_dt(item.get('updated_at'))
        line = StockTakeLine.objects.filter(sync_id=sid_uuid).first()
        if line is None:
            line = StockTakeLine.objects.filter(stock_take=take, batch=batch).first()

        if line is None:
            StockTakeLine.objects.create(
                sync_id=sid_uuid,
                stock_take=take,
                batch=batch,
                system_quantity=int(item['system_quantity']),
                physical_quantity=item.get('physical_quantity'),
                reason=item.get('reason', ''),
                adjustment_movement=adj_movement,
            )
            stats['stock_take_lines']['created'] += 1
        elif _should_apply_update(line.updated_at, remote_updated):
            line.system_quantity = int(item['system_quantity'])
            line.physical_quantity = item.get('physical_quantity')
            line.reason = item.get('reason', '')
            line.adjustment_movement = adj_movement
            line.save()
            stats['stock_take_lines']['updated'] += 1
        else:
            stats['stock_take_lines']['skipped'] += 1

    # 8. AuditLogs (append-only, deduplicated by sync_id)
    for item in payload.get('audit_logs', []):
        sid_uuid = uuid.UUID(item['sync_id'])
        if AuditLog.objects.filter(sync_id=sid_uuid).exists():
            stats['audit_logs']['skipped'] += 1
            continue
        actor = resolve_user(item.get('actor_sync_id'))
        AuditLog.objects.create(
            sync_id=sid_uuid,
            actor=actor,
            action=item['action'],
            entity_type=item['entity_type'],
            entity_id=item.get('entity_id', ''),
            summary=item['summary'][:255],
            changes=item.get('changes') or {},
            ip_address=item.get('ip_address'),
            created_at=_parse_dt(item.get('created_at')) or timezone.now(),
        )
        stats['audit_logs']['created'] += 1

    return stats


def _http_json(url: str, *, method: str = 'GET', token: str = '', data: dict | None = None, timeout: int = 15) -> dict:
    body = None
    headers = {'Accept': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    if data is not None:
        body = json.dumps(data).encode('utf-8')
        headers['Content-Type'] = 'application/json'

    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode('utf-8')
        return json.loads(raw) if raw else {}


def _format_stats_summary(prefix: str, stats: dict) -> str:
    parts = []
    for key, counts in stats.items():
        created = counts.get('created', 0)
        updated = counts.get('updated', 0)
        if created or updated:
            parts.append(f'{key}: +{created}/~{updated}')
    return f'{prefix}: ' + (', '.join(parts) if parts else 'no changes')


def check_remote_connectivity(remote_url: str | None = None, token: str | None = None, timeout: int = 5) -> dict:
    """Check if the configured online sync hub is currently reachable."""
    state = SyncState.get_solo()
    base_url = (remote_url or getattr(settings, 'SYNC_REMOTE_URL', '') or state.remote_url or '').strip().rstrip('/')
    api_token = (token if token is not None else (getattr(settings, 'SYNC_API_TOKEN', '') or state.api_token)) or ''
    if not base_url:
        return {'configured': False, 'reachable': False, 'message': 'Remote server URL is not configured.'}
    if not api_token:
        return {'configured': False, 'reachable': False, 'message': 'Sync API token is not configured.'}

    try:
        res = _http_json(f'{base_url}/api/sync/health/', method='GET', token=api_token, timeout=timeout)
        return {
            'configured': True,
            'reachable': True,
            'remote_node': res.get('node_name', 'online-hub'),
            'server_time': res.get('server_time'),
            'message': 'Online server reachable.',
        }
    except urllib.error.HTTPError as exc:
        return {
            'configured': True,
            'reachable': False,
            'message': f'Online server returned HTTP {exc.code}.',
        }
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {
            'configured': True,
            'reachable': False,
            'message': f'Offline / remote unreachable ({exc}).',
        }


def sync_with_remote(remote_url: str | None = None, token: str | None = None, timeout: int = 15, actor=None) -> dict:
    """
    Perform server-to-server push and pull synchronization with the online hub.
    Never stores any data in the browser; runs strictly between Django databases.
    """
    state = SyncState.get_solo()
    base_url = (remote_url or getattr(settings, 'SYNC_REMOTE_URL', '') or state.remote_url or '').strip().rstrip('/')
    api_token = (token if token is not None else (getattr(settings, 'SYNC_API_TOKEN', '') or state.api_token)) or ''

    if not base_url or not api_token:
        msg = 'Set SYNC_REMOTE_URL and SYNC_API_TOKEN to enable server-to-server sync.'
        state.last_sync_status = SyncState.Status.ERROR
        state.last_sync_summary = msg
        state.save()
        return {'ok': False, 'status': SyncState.Status.ERROR, 'message': msg}

    if state.remote_url != base_url:
        state.remote_url = base_url

    try:
        push_started_at = timezone.now()
        push_payload = export_changes(since=state.last_pushed_at)
        push_resp = _http_json(
            f'{base_url}/api/sync/push/',
            method='POST',
            token=api_token,
            data=push_payload,
            timeout=timeout,
        )

        pull_url = f'{base_url}/api/sync/pull/'
        if state.last_pulled_at is not None:
            query = urllib.parse.urlencode({'since': _dt_to_iso(state.last_pulled_at)})
            pull_url = f'{pull_url}?{query}'
        pull_payload = _http_json(pull_url, method='GET', token=api_token, timeout=timeout)
        pull_stats = apply_changes(pull_payload)

        now = timezone.now()
        remote_server_time = _parse_dt(pull_payload.get('server_time')) or now
        state.last_pushed_at = push_started_at
        state.last_pulled_at = remote_server_time
        state.last_sync_at = now
        state.last_sync_status = SyncState.Status.OK

        push_stats = push_resp.get('stats', {})
        summary = (
            f"{_format_stats_summary('Pushed', push_stats)} | "
            f"{_format_stats_summary('Pulled', pull_stats)}"
        )
        state.last_sync_summary = summary
        state.save()

        if actor is not None:
            AuditLog.objects.create(
                actor=actor,
                action='SYNC',
                entity_type='SyncState',
                entity_id=str(state.pk),
                summary=f'Server sync completed ({summary[:200]})',
                changes={'push': push_stats, 'pull': pull_stats},
            )

        return {
            'ok': True,
            'status': SyncState.Status.OK,
            'message': summary,
            'push_stats': push_stats,
            'pull_stats': pull_stats,
        }
    except urllib.error.HTTPError as exc:
        msg = f'Remote server rejected sync (HTTP {exc.code}).'
        state.last_sync_at = timezone.now()
        state.last_sync_status = SyncState.Status.ERROR
        state.last_sync_summary = msg
        state.save()
        return {'ok': False, 'status': SyncState.Status.ERROR, 'message': msg}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        msg = f'Remote server unreachable (running offline): {exc}'
        state.last_sync_at = timezone.now()
        state.last_sync_status = SyncState.Status.OFFLINE
        state.last_sync_summary = msg
        state.save()
        return {'ok': False, 'status': SyncState.Status.OFFLINE, 'message': msg}
