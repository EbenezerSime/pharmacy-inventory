from datetime import date
import json
import os
import socket

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .cloud_backup import (
    create_raw_backup_snapshot,
    get_cloud_backup_config,
    upload_backup_to_cloud_storage,
)

from .exports import export_report_excel, export_report_pdf
from .forms import (
    EmailOrPhoneLoginForm,
    ProductForm,
    ReceiveStockForm,
    SupplierForm,
    UserCreateForm,
    UserEditForm,
)
from .models import (
    Batch,
    Product,
    StockMovement,
    Supplier,
    SyncState,
    User,
)
from .sync import (
    apply_changes,
    check_remote_connectivity,
    export_changes,
    sync_with_remote,
    verify_sync_token,
)
from .permissions import (
    any_staff_required,
    owner_required,
    pharmacist_or_owner_required,
)
from .reports import (
    get_dashboard_summary,
    get_expiry_report,
    get_low_stock_report,
    get_movement_history_report,
    get_movers_report,
    get_stock_value_report,
)
from .services import (
    InventoryError,
    diff_snapshots,
    get_client_ip,
    preview_fefo_allocation,
    receive_stock,
    record_audit,
    sell_cart_fefo,
    snapshot_fields,
    write_off_expired_batch,
)
from .tunnel import (
    find_tunnel_provider,
    get_active_tunnel,
    start_tunnel,
    stop_tunnel,
)


def _safe_next_url(request, candidate: str | None, fallback: str) -> str:
    if candidate and url_has_allowed_host_and_scheme(
        url=candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback


def _get_lan_ipv4_addresses() -> list[str]:
    ips = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(('8.8.8.8', 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith('127.'):
                ips.append(ip)
        finally:
            sock.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith('127.') and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


@require_GET
def health_check_view(request):
    """Lightweight health check for cloud PaaS, Docker, and LAN device checks."""
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
        db_ok = True
    except Exception:
        db_ok = False
    status_code = 200 if db_ok else 503
    return JsonResponse(
        {
            'status': 'ok' if db_ok else 'error',
            'app_mode': getattr(settings, 'APP_MODE', 'offline'),
            'db_ok': db_ok,
        },
        status=status_code,
    )


@require_GET
def service_worker_view(request):
    """
    Minimal network-only PWA service worker so the app can be installed on
    laptops, desktops, and phones without caching any pharmacy data in the browser.
    """
    js = (
        "self.addEventListener('install', () => self.skipWaiting());\n"
        "self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));\n"
        "self.addEventListener('fetch', (event) => {\n"
        "  event.respondWith(fetch(event.request));\n"
        "});\n"
    )
    resp = HttpResponse(js, content_type='application/javascript')
    resp['Service-Worker-Allowed'] = '/'
    resp['Cache-Control'] = 'no-cache'
    return resp


def _build_qr_svg(url: str) -> str:
    try:
        import qrcode
        from qrcode.image.svg import SvgPathImage

        img = qrcode.make(url, image_factory=SvgPathImage, box_size=8, border=2)
        return img.to_string(encoding='unicode')
    except Exception:
        return ''


@require_GET
def install_app_view(request):
    """Public install landing page so anyone with the link can install the app on laptop or phone."""
    tunnel = get_active_tunnel()
    if tunnel['active']:
        install_url = f"{tunnel['url']}/install/"
        app_url = f"{tunnel['url']}/"
    else:
        install_url = request.build_absolute_uri('/install/')
        app_url = request.build_absolute_uri('/')
    return render(
        request,
        'inventory/install_app.html',
        {
            'install_url': install_url,
            'app_url': app_url,
            'share_qr_svg': _build_qr_svg(install_url),
        },
    )


def login_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    next_raw = request.POST.get('next') or request.GET.get('next') or ''
    form = EmailOrPhoneLoginForm(request, data=request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.get_user()
        login(request, user)
        record_audit(
            actor=user,
            action='LOGIN',
            entity_type='User',
            entity_id=user.pk,
            summary=f'{user.name} signed in ({user.get_role_display()})',
            ip_address=get_client_ip(request),
        )
        return redirect(_safe_next_url(request, next_raw, 'dashboard'))
    return render(request, 'registration/login.html', {'form': form, 'next': next_raw})


@login_required
@require_POST
def logout_view(request):
    record_audit(
        actor=request.user,
        action='LOGOUT',
        entity_type='User',
        entity_id=request.user.pk,
        summary=f'{request.user.name} signed out',
        ip_address=get_client_ip(request),
    )
    logout(request)
    return redirect('login')


@any_staff_required
def dashboard_view(request):
    summary = get_dashboard_summary(request.user)
    return render(request, 'inventory/dashboard.html', {'summary': summary})


@any_staff_required
def product_list_view(request):
    q = (request.GET.get('q') or '').strip()
    category = (request.GET.get('category') or '').strip()
    status_filter = (request.GET.get('status') or '').strip()

    products = Product.objects.with_stock().order_by('name')
    if q:
        products = products.filter(
            Q(name__icontains=q) | Q(generic_name__icontains=q) | Q(barcode__icontains=q)
        )
    if category:
        products = products.filter(category=category)

    product_rows = list(products)
    if status_filter == 'LOW':
        product_rows = [p for p in product_rows if 0 < p.sellable_stock <= p.reorder_level]
    elif status_filter == 'OUT':
        product_rows = [p for p in product_rows if p.sellable_stock <= 0]
    elif status_filter == 'IN':
        product_rows = [p for p in product_rows if p.sellable_stock > p.reorder_level]

    categories = list(
        Product.objects.values_list('category', flat=True).distinct().order_by('category')
    )
    return render(
        request,
        'inventory/product_list.html',
        {
            'products': product_rows,
            'categories': categories,
            'q': q,
            'selected_category': category,
            'status_filter': status_filter,
        },
    )


@any_staff_required
def product_detail_view(request, pk):
    product = get_object_or_404(Product.objects.with_stock(), pk=pk)
    batches = list(
        Batch.objects.with_quantity()
        .select_related('supplier')
        .filter(product=product)
        .order_by('expiry_date', 'created_at')
    )
    movements = list(
        StockMovement.objects.select_related('batch', 'performed_by')
        .filter(product=product)[:40]
    )
    return render(
        request,
        'inventory/product_detail.html',
        {
            'product': product,
            'batches': batches,
            'movements': movements,
        },
    )


@pharmacist_or_owner_required
def product_create_view(request):
    form = ProductForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        product = form.save()
        record_audit(
            actor=request.user,
            action='CREATE',
            entity_type='Product',
            entity_id=product.pk,
            summary=f'Created product "{product.name}"',
            changes=snapshot_fields(
                product,
                ['name', 'generic_name', 'category', 'unit', 'barcode', 'reorder_level', 'selling_price'],
            ),
            ip_address=get_client_ip(request),
        )
        messages.success(request, f'Product "{product.name}" created.')
        return redirect('product_detail', pk=product.pk)
    categories = list(Product.objects.values_list('category', flat=True).distinct().order_by('category'))
    return render(request, 'inventory/product_form.html', {'form': form, 'is_edit': False, 'categories': categories})


@pharmacist_or_owner_required
def product_edit_view(request, pk):
    product = get_object_or_404(Product, pk=pk)
    fields = ['name', 'generic_name', 'category', 'unit', 'barcode', 'reorder_level', 'selling_price', 'is_active']
    before = snapshot_fields(product, fields)
    form = ProductForm(request.POST or None, instance=product)
    if request.method == 'POST' and form.is_valid():
        updated = form.save()
        after = snapshot_fields(updated, fields)
        diffs = diff_snapshots(before, after)
        record_audit(
            actor=request.user,
            action='UPDATE',
            entity_type='Product',
            entity_id=updated.pk,
            summary=f'Updated product "{updated.name}"',
            changes=diffs,
            ip_address=get_client_ip(request),
        )
        messages.success(request, f'Product "{updated.name}" updated.')
        return redirect('product_detail', pk=updated.pk)
    categories = list(Product.objects.values_list('category', flat=True).distinct().order_by('category'))
    return render(
        request,
        'inventory/product_form.html',
        {'form': form, 'is_edit': True, 'product': product, 'categories': categories},
    )


@pharmacist_or_owner_required
def supplier_list_view(request):
    q = (request.GET.get('q') or '').strip()
    suppliers = Supplier.objects.all()
    if q:
        suppliers = suppliers.filter(Q(name__icontains=q) | Q(contact__icontains=q))
    return render(request, 'inventory/supplier_list.html', {'suppliers': suppliers, 'q': q})


@pharmacist_or_owner_required
def supplier_create_view(request):
    form = SupplierForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        supplier = form.save()
        record_audit(
            actor=request.user,
            action='CREATE',
            entity_type='Supplier',
            entity_id=supplier.pk,
            summary=f'Added supplier "{supplier.name}"',
            changes=snapshot_fields(supplier, ['name', 'contact', 'terms', 'is_active']),
            ip_address=get_client_ip(request),
        )
        messages.success(request, f'Supplier "{supplier.name}" added.')
        return redirect('supplier_list')
    return render(request, 'inventory/supplier_form.html', {'form': form, 'is_edit': False})


@pharmacist_or_owner_required
def supplier_edit_view(request, pk):
    supplier = get_object_or_404(Supplier, pk=pk)
    fields = ['name', 'contact', 'terms', 'is_active']
    before = snapshot_fields(supplier, fields)
    form = SupplierForm(request.POST or None, instance=supplier)
    if request.method == 'POST' and form.is_valid():
        updated = form.save()
        diffs = diff_snapshots(before, snapshot_fields(updated, fields))
        record_audit(
            actor=request.user,
            action='UPDATE',
            entity_type='Supplier',
            entity_id=updated.pk,
            summary=f'Updated supplier "{updated.name}"',
            changes=diffs,
            ip_address=get_client_ip(request),
        )
        messages.success(request, f'Supplier "{updated.name}" updated.')
        return redirect('supplier_list')
    return render(
        request,
        'inventory/supplier_form.html',
        {'form': form, 'is_edit': True, 'supplier': supplier},
    )


@any_staff_required
def batch_list_view(request):
    q = (request.GET.get('q') or '').strip()
    bucket = (request.GET.get('bucket') or '').strip()
    show_empty = request.GET.get('show_empty') == '1'

    batches = Batch.objects.with_quantity().select_related('product', 'supplier').order_by('expiry_date', 'id')
    if q:
        batches = batches.filter(
            Q(batch_number__icontains=q) | Q(product__name__icontains=q) | Q(product__barcode__icontains=q)
        )
    if not show_empty:
        batches = batches.filter(annotated_quantity__gt=0)

    today = timezone.localdate()
    rows = []
    for b in batches:
        b_bucket = b.expiry_bucket(as_of=today)
        if bucket and b_bucket != bucket:
            continue
        rows.append(b)

    return render(
        request,
        'inventory/batch_list.html',
        {'batches': rows, 'q': q, 'bucket': bucket, 'show_empty': show_empty},
    )


@pharmacist_or_owner_required
def receive_stock_view(request):
    initial = {}
    if request.GET.get('product'):
        initial['product'] = request.GET.get('product')
    form = ReceiveStockForm(request.POST or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        cd = form.cleaned_data
        try:
            batch, movement = receive_stock(
                product=cd['product'],
                supplier=cd['supplier'],
                batch_number=cd['batch_number'],
                expiry_date=cd['expiry_date'],
                quantity=cd['quantity'],
                cost_price=cd['cost_price'],
                user=request.user,
                reference=cd['reference'],
                notes=cd['notes'],
                ip_address=get_client_ip(request),
            )
            messages.success(
                request,
                f'Received +{cd["quantity"]} {cd["product"].unit}(s) of {cd["product"].name} '
                f'(Batch {batch.batch_number}, Exp {batch.expiry_date}).',
            )
            return redirect('receive_stock')
        except InventoryError as exc:
            form.add_error(None, str(exc))

    recent_receipts = (
        StockMovement.objects.select_related('product', 'batch', 'performed_by')
        .filter(movement_type=StockMovement.MovementType.RECEIVED)[:12]
    )
    return render(
        request,
        'inventory/receive_stock.html',
        {'form': form, 'recent_receipts': recent_receipts},
    )


@pharmacist_or_owner_required
def sell_stock_view(request):
    products = list(Product.objects.with_stock().filter(is_active=True).order_by('name'))
    if request.method == 'POST':
        product_ids = request.POST.getlist('product_id')
        quantities = request.POST.getlist('quantity')
        reference = (request.POST.get('reference') or '').strip()
        notes = (request.POST.get('notes') or '').strip()

        items = []
        parse_errors = []
        for pid, qty_raw in zip(product_ids, quantities):
            if not pid or not qty_raw:
                continue
            try:
                qty = int(qty_raw)
                prod = Product.objects.get(pk=int(pid), is_active=True)
                items.append((prod, qty))
            except (ValueError, Product.DoesNotExist):
                parse_errors.append('Invalid product or quantity row.')

        if parse_errors:
            for err in parse_errors:
                messages.error(request, err)
        else:
            try:
                movements = sell_cart_fefo(
                    items=items,
                    user=request.user,
                    reference=reference,
                    notes=notes,
                    ip_address=get_client_ip(request),
                )
                breakdown = ', '.join(
                    f'{abs(m.quantity_delta)}x {m.product.name} (Batch {m.batch.batch_number}, Exp {m.batch.expiry_date})'
                    for m in movements
                )
                messages.success(request, f'Sale recorded (oldest expiry first): {breakdown}')
                return redirect('sell_stock')
            except InventoryError as exc:
                messages.error(request, str(exc))

    recent_sales = (
        StockMovement.objects.select_related('product', 'batch', 'performed_by')
        .filter(movement_type=StockMovement.MovementType.SOLD)[:15]
    )
    return render(
        request,
        'inventory/sell_stock.html',
        {'products': products, 'recent_sales': recent_sales},
    )


@pharmacist_or_owner_required
def fefo_preview_api(request):
    product_id = request.GET.get('product_id')
    barcode = (request.GET.get('barcode') or '').strip()
    try:
        qty = int(request.GET.get('quantity') or 1)
    except ValueError:
        qty = 1

    product = None
    if product_id:
        product = Product.objects.filter(pk=product_id, is_active=True).first()
    elif barcode:
        product = Product.objects.filter(barcode=barcode, is_active=True).first()

    if not product:
        return JsonResponse({'error': 'Product not found'}, status=404)

    plan = preview_fefo_allocation(product, qty)
    return JsonResponse({
        'product_id': product.pk,
        'product_name': product.name,
        'unit': product.get_unit_display(),
        'selling_price': str(product.selling_price),
        'total_available': plan['total_available'],
        'shortfall': plan['shortfall'],
        'allocations': plan['allocations'],
    })


@pharmacist_or_owner_required
@require_POST
def write_off_expired_view(request, batch_id):
    batch = get_object_or_404(Batch, pk=batch_id)
    try:
        mv = write_off_expired_batch(batch=batch, user=request.user, ip_address=get_client_ip(request))
        messages.success(
            request,
            f'Wrote off {abs(mv.quantity_delta)} expired units from batch {batch.batch_number}.',
        )
    except InventoryError as exc:
        messages.error(request, str(exc))
    next_url = _safe_next_url(request, request.POST.get('next'), 'alerts')
    return redirect(next_url)


@any_staff_required
def alerts_view(request):
    low_data = get_low_stock_report()
    expiry_data = get_expiry_report(window_days=90, include_costs=request.user.can_view_costs)
    return render(
        request,
        'inventory/alerts.html',
        {
            'low_data': low_data,
            'expiry_data': expiry_data,
        },
    )


@pharmacist_or_owner_required
def reports_hub_view(request):
    return render(request, 'inventory/reports_hub.html')


@pharmacist_or_owner_required
def report_detail_view(request, report_type):
    include_costs = request.user.can_view_costs
    export_fmt = request.GET.get('export')
    category = (request.GET.get('category') or '').strip()

    if report_type == 'stock_value':
        data = get_stock_value_report(include_costs=include_costs, category=category)
        title = 'Current Stock Value'
    elif report_type == 'low_stock':
        data = get_low_stock_report(category=category)
        title = 'Low Stock & Out-of-Stock'
    elif report_type == 'expiry':
        try:
            window = int(request.GET.get('window') or 90)
        except ValueError:
            window = 90
        bucket_filter = (request.GET.get('bucket') or '').strip()
        data = get_expiry_report(
            window_days=window,
            include_costs=include_costs,
            bucket_filter=bucket_filter,
        )
        title = 'Near-Expiry & Expired Stock'
    elif report_type == 'movers':
        try:
            days = int(request.GET.get('days') or 30)
        except ValueError:
            days = 30
        data = get_movers_report(days=days, category=category)
        title = 'Fast & Slow Movers'
    elif report_type == 'movement_history':
        product_id = request.GET.get('product') or None
        movement_type = request.GET.get('type') or ''
        date_from_raw = request.GET.get('date_from') or ''
        date_to_raw = request.GET.get('date_to') or ''
        try:
            date_from = date.fromisoformat(date_from_raw) if date_from_raw else None
            date_to = date.fromisoformat(date_to_raw) if date_to_raw else None
        except ValueError:
            messages.warning(request, 'Invalid date filter ignored; showing unfiltered dates.')
            date_from = None
            date_to = None
        data = get_movement_history_report(
            product_id=product_id,
            movement_type=movement_type,
            date_from=date_from,
            date_to=date_to,
        )
        title = 'Stock Movement History per Product'
    else:
        messages.error(request, 'Unknown report requested.')
        return redirect('reports_hub')

    if export_fmt == 'xlsx':
        return export_report_excel(report_type, data, request.user)
    if export_fmt == 'pdf':
        return export_report_pdf(report_type, data, request.user)

    categories = list(Product.objects.values_list('category', flat=True).distinct().order_by('category'))
    products = list(Product.objects.order_by('name'))
    return render(
        request,
        'inventory/report_view.html',
        {
            'report_type': report_type,
            'title': title,
            'data': data,
            'categories': categories,
            'products': products,
            'movement_types': StockMovement.MovementType.choices,
            'selected_category': category,
        },
    )


@owner_required
def user_list_view(request):
    users = User.objects.all().order_by('name', 'id')
    return render(request, 'inventory/user_list.html', {'users': users})


@owner_required
def user_create_view(request):
    form = UserCreateForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        record_audit(
            actor=request.user,
            action='USER_CREATE',
            entity_type='User',
            entity_id=user.pk,
            summary=f'Created user "{user.name}" with role {user.get_role_display()}',
            changes={
                'name': user.name,
                'email': user.email,
                'phone': user.phone,
                'role': user.role,
                'is_active': user.is_active,
            },
            ip_address=get_client_ip(request),
        )
        messages.success(request, f'User "{user.name}" created.')
        return redirect('user_list')
    return render(request, 'inventory/user_form.html', {'form': form, 'is_edit': False})


@owner_required
def user_edit_view(request, pk):
    target_user = get_object_or_404(User, pk=pk)
    fields = ['name', 'email', 'phone', 'role', 'is_active']
    before = snapshot_fields(target_user, fields)
    form = UserEditForm(request.POST or None, instance=target_user)
    if request.method == 'POST' and form.is_valid():
        if target_user.pk == request.user.pk and not form.cleaned_data['is_active']:
            form.add_error('is_active', 'You cannot deactivate your own account.')
        elif target_user.pk == request.user.pk and form.cleaned_data['role'] != User.Role.OWNER:
            form.add_error('role', 'You cannot remove your own Owner role.')
        else:
            updated = form.save()
            diffs = diff_snapshots(before, snapshot_fields(updated, fields))
            if form.cleaned_data.get('new_password'):
                diffs['password'] = {'old': '***', 'new': '*** (reset)'}
            action = 'ROLE_CHANGE' if 'role' in diffs else 'USER_UPDATE'
            record_audit(
                actor=request.user,
                action=action,
                entity_type='User',
                entity_id=updated.pk,
                summary=f'Updated user "{updated.name}"',
                changes=diffs,
                ip_address=get_client_ip(request),
            )
            messages.success(request, f'User "{updated.name}" updated.')
            return redirect('user_list')
    return render(
        request,
        'inventory/user_form.html',
        {'form': form, 'is_edit': True, 'target_user': target_user},
    )


@owner_required
def download_backup_view(request):
    """Download a safe, consistent snapshot of the pharmacy database."""
    data, ext, content_type = create_raw_backup_snapshot()
    stamp = timezone.localtime().strftime('%Y%m%d-%H%M')
    filename = f'pharmacy-backup-{stamp}.{ext}'
    resp = HttpResponse(data, content_type=content_type)
    resp['Content-Disposition'] = f'attachment; filename="{filename}"'
    return resp


@owner_required
def sync_status_view(request):
    """Owner hub for shareable install links, automatic cloud backup, and server sync."""
    state = SyncState.get_solo()

    if request.method == 'POST':
        action = request.POST.get('action', 'sync')
        if action == 'save_settings':
            state.auto_backup_enabled = request.POST.get('auto_backup_enabled') == '1'
            try:
                interval = int(request.POST.get('backup_interval_minutes') or 15)
            except ValueError:
                interval = 15
            state.backup_interval_minutes = max(1, min(1440, interval))

            state.remote_url = (request.POST.get('remote_url') or '').strip().rstrip('/')
            new_token = (request.POST.get('api_token') or '').strip()
            if new_token:
                state.api_token = new_token

            state.s3_endpoint_url = (request.POST.get('s3_endpoint_url') or '').strip().rstrip('/')
            state.s3_bucket = (request.POST.get('s3_bucket') or '').strip().strip('/')
            state.s3_region = (request.POST.get('s3_region') or 'auto').strip() or 'auto'
            state.s3_prefix = (request.POST.get('s3_prefix') or 'pharmacy-backups/').strip().lstrip('/')
            state.s3_access_key = (request.POST.get('s3_access_key') or '').strip()
            new_s3_secret = (request.POST.get('s3_secret_key') or '').strip()
            if new_s3_secret:
                state.s3_secret_key = new_s3_secret

            state.save()
            messages.success(request, 'Cloud backup & sync settings saved.')
            return redirect('sync_status')

        if action == 'sync':
            result = sync_with_remote(actor=request.user)
            if result['ok']:
                messages.success(request, f"Sync completed: {result['message']}")
            elif result['status'] == SyncState.Status.OFFLINE:
                messages.warning(request, result['message'])
            else:
                messages.error(request, result['message'])
            return redirect('sync_status')

        if action == 'cloud_backup':
            result = upload_backup_to_cloud_storage(force=True)
            if result['ok']:
                messages.success(request, f"Cloud backup complete: {result['message']}")
            elif result['status'] == SyncState.Status.OFFLINE:
                messages.warning(request, result['message'])
            else:
                messages.error(request, result['message'])
            return redirect('sync_status')

        if action == 'start_tunnel':
            raw_port = str(request.get_port() or '').strip()
            if raw_port in ('', '80', '443'):
                local_port = int(os.environ.get('PORT', '8000') or 8000)
            else:
                try:
                    local_port = int(raw_port)
                except ValueError:
                    local_port = 8000
            result = start_tunnel(port=local_port)
            if result['ok']:
                messages.success(request, result['message'])
            else:
                messages.error(request, result['message'])
            return redirect('sync_status')

        if action == 'stop_tunnel':
            stopped = stop_tunnel()
            if stopped:
                messages.info(request, 'Public share link stopped.')
            else:
                messages.info(request, 'No active public share link was running.')
            return redirect('sync_status')

    remote_url = (getattr(settings, 'SYNC_REMOTE_URL', '') or state.remote_url or '').strip()
    token_configured = bool(getattr(settings, 'SYNC_API_TOKEN', '') or state.api_token)
    cloud_cfg = get_cloud_backup_config(state)
    connectivity = check_remote_connectivity()

    port = request.get_port()
    scheme = 'https' if request.is_secure() else 'http'
    port_suffix = '' if (scheme == 'http' and port == '80') or (scheme == 'https' and port == '443') else f':{port}'
    lan_urls = [f'{scheme}://{ip}{port_suffix}/' for ip in _get_lan_ipv4_addresses()]
    current_url = request.build_absolute_uri('/')
    lan_share_url = (
        lan_urls[0]
        if lan_urls and ('127.0.0.1' in current_url or 'localhost' in current_url)
        else current_url
    )

    tunnel = get_active_tunnel()
    tunnel_provider, _ = find_tunnel_provider()
    if tunnel['active']:
        public_app_url = f"{tunnel['url']}/"
        public_install_url = f"{tunnel['url']}/install/"
        share_url = public_install_url
    else:
        public_app_url = ''
        public_install_url = ''
        share_url = (
            f"{lan_share_url.rstrip('/')}/install/"
            if lan_share_url
            else request.build_absolute_uri('/install/')
        )
    share_qr_svg = _build_qr_svg(share_url)

    return render(
        request,
        'inventory/sync_status.html',
        {
            'sync_state': state,
            'app_mode': getattr(settings, 'APP_MODE', 'offline'),
            'sync_node_name': getattr(settings, 'SYNC_NODE_NAME', 'pharmacy-node'),
            'remote_url': remote_url,
            'token_configured': token_configured,
            'cloud_cfg': cloud_cfg,
            's3_secret_configured': bool(cloud_cfg['secret_key']),
            'connectivity': connectivity,
            'db_engine': settings.DATABASES['default']['ENGINE'].rsplit('.', 1)[-1],
            'current_url': current_url,
            'lan_urls': lan_urls,
            'lan_share_url': lan_share_url,
            'tunnel': tunnel,
            'tunnel_provider': tunnel_provider,
            'public_app_url': public_app_url,
            'public_install_url': public_install_url,
            'share_url': share_url,
            'share_qr_svg': share_qr_svg,
        },
    )


@csrf_exempt
@require_GET
def api_sync_health(request):
    ok, status_code, message = verify_sync_token(request)
    if not ok:
        return JsonResponse({'error': message}, status=status_code)
    return JsonResponse(
        {
            'ok': True,
            'node_name': getattr(settings, 'SYNC_NODE_NAME', 'pharmacy-node'),
            'app_mode': getattr(settings, 'APP_MODE', 'online'),
            'server_time': timezone.now().isoformat(),
        }
    )


@csrf_exempt
@require_POST
def api_sync_push(request):
    ok, status_code, message = verify_sync_token(request)
    if not ok:
        return JsonResponse({'error': message}, status=status_code)
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)

    stats = apply_changes(payload)
    return JsonResponse(
        {
            'ok': True,
            'server_time': timezone.now().isoformat(),
            'stats': stats,
        }
    )


@csrf_exempt
@require_GET
def api_sync_pull(request):
    ok, status_code, message = verify_sync_token(request)
    if not ok:
        return JsonResponse({'error': message}, status=status_code)
    since = (request.GET.get('since') or '').strip() or None
    return JsonResponse(export_changes(since=since))
