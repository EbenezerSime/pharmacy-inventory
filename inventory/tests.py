from datetime import timedelta
from decimal import Decimal
import gzip
import io
import json
from unittest.mock import patch
import uuid

import openpyxl
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from inventory.models import (
    AuditLog,
    Batch,
    Product,
    StockMovement,
    StockTake,
    Supplier,
    SyncState,
    User,
)
from inventory.services import (
    InsufficientStockError,
    InventoryError,
    adjust_stock,
    create_stock_take,
    finalize_stock_take,
    receive_stock,
    sell_cart_fefo,
    sell_product_fefo,
    write_off_expired_batch,
)
from inventory.sync import export_changes, sync_with_remote


class PharmacyInventoryTestSuite(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            name='Owner User',
            email='owner@test.local',
            phone='+10000001',
            password='Secret123!',
        )
        self.pharmacist = User.objects.create_user(
            name='Pharmacist User',
            email='pharm@test.local',
            phone='+10000002',
            password='Secret123!',
            role=User.Role.PHARMACIST,
        )
        self.phone_pharmacist = User.objects.create_user(
            name='Phone Pharmacist',
            phone='+10000003',  # Phone-only user
            password='Secret123!',
            role=User.Role.PHARMACIST,
        )
        self.supplier = Supplier.objects.create(
            name='Test Pharma Wholesale',
            contact='orders@testpharma.local',
            terms='Net 30',
        )
        self.product = Product.objects.create(
            name='Amoxicillin 500mg',
            generic_name='Amoxicillin',
            category='Antibiotics',
            unit=Product.Unit.STRIP,
            barcode='1234567890123',
            reorder_level=10,
            selling_price=Decimal('10.00'),
        )
        self.today = timezone.localdate()

    def test_login_by_email_and_phone_and_inactive_blocked(self):
        # Login with email
        res = self.client.post(reverse('login'), {'identifier': 'owner@test.local', 'password': 'Secret123!'})
        self.assertRedirects(res, reverse('dashboard'))
        self.client.post(reverse('logout'))

        # Login with phone-only pharmacist account
        res = self.client.post(reverse('login'), {'identifier': '+10000003', 'password': 'Secret123!'})
        self.assertRedirects(res, reverse('dashboard'))
        self.client.post(reverse('logout'))

        # Deactivated user cannot sign in
        self.phone_pharmacist.is_active = False
        self.phone_pharmacist.save()
        res = self.client.post(reverse('login'), {'identifier': '+10000003', 'password': 'Secret123!'})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.wsgi_request.user.is_authenticated)

    def test_role_permissions_enforced(self):
        # Only Admin (OWNER) and Pharmacist roles exist
        self.assertEqual([code for code, _ in User.Role.choices], ['OWNER', 'PHARMACIST'])

        receive_stock(
            product=self.product,
            supplier=self.supplier,
            batch_number='B-COST-1',
            expiry_date=self.today + timedelta(days=120),
            quantity=20,
            cost_price=Decimal('4.37'),
            user=self.owner,
        )

        # Pharmacist: can manage stock & view operational reports, cannot see costs or manage users/audit log
        self.client.force_login(self.pharmacist)
        self.assertEqual(self.client.get(reverse('product_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('receive_stock')).status_code, 200)
        self.assertEqual(self.client.get(reverse('sell_stock')).status_code, 200)
        self.assertEqual(self.client.get(reverse('reports_hub')).status_code, 200)
        self.assertEqual(self.client.get(reverse('user_list')).status_code, 403)
        self.assertEqual(self.client.get(reverse('sync_status')).status_code, 403)

        res_detail = self.client.get(reverse('product_detail', args=[self.product.pk]))
        self.assertEqual(res_detail.status_code, 200)
        self.assertNotContains(res_detail, '4.37')

        # Pharmacist stock_value report hides cost & profit
        res_val = self.client.get(reverse('report_detail', args=['stock_value']))
        self.assertEqual(res_val.status_code, 200)
        self.assertNotContains(res_val, '4.37')

        # Admin (Owner) sees cost & profit and can manage users & audit log
        self.client.force_login(self.owner)
        res_owner_val = self.client.get(reverse('report_detail', args=['stock_value']))
        self.assertContains(res_owner_val, '4.37')
        self.assertEqual(self.client.get(reverse('user_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('sync_status')).status_code, 200)

    def test_fefo_sells_oldest_non_expired_batch_first_and_skips_expired(self):
        # Expired batch should NEVER be sold
        b_expired, _ = receive_stock(
            product=self.product,
            supplier=self.supplier,
            batch_number='B-EXPIRED',
            expiry_date=self.today - timedelta(days=5),
            quantity=15,
            cost_price=Decimal('5.00'),
            user=self.owner,
            allow_expired=True,
        )
        # Newer expiry batch received FIRST
        b_later, _ = receive_stock(
            product=self.product,
            supplier=self.supplier,
            batch_number='B-LATER',
            expiry_date=self.today + timedelta(days=120),
            quantity=20,
            cost_price=Decimal('5.00'),
            user=self.pharmacist,
        )
        # Earlier expiry batch received SECOND
        b_sooner, _ = receive_stock(
            product=self.product,
            supplier=self.supplier,
            batch_number='B-SOONER',
            expiry_date=self.today + timedelta(days=25),
            quantity=10,
            cost_price=Decimal('5.00'),
            user=self.pharmacist,
        )

        # Sell 14 units -> must take all 10 from B-SOONER and 4 from B-LATER, leaving B-EXPIRED untouched
        movements = sell_product_fefo(
            product=self.product,
            quantity=14,
            user=self.pharmacist,
            reference='RX-100',
        )
        self.assertEqual(len(movements), 2)
        self.assertEqual(b_sooner.quantity, 0)
        self.assertEqual(b_later.quantity, 16)
        self.assertEqual(b_expired.quantity, 15)
        self.assertEqual(self.product.sellable_stock, 16)
        self.assertEqual(self.product.current_stock, 31)

        # Attempting to sell more than sellable_stock fails atomically
        other = Product.objects.create(
            name='Paracetamol',
            category='Analgesics',
            unit=Product.Unit.STRIP,
            reorder_level=5,
            selling_price=Decimal('2.00'),
        )
        receive_stock(
            product=other,
            supplier=self.supplier,
            batch_number='P-1',
            expiry_date=self.today + timedelta(days=90),
            quantity=5,
            cost_price=Decimal('1.00'),
            user=self.pharmacist,
        )
        with self.assertRaises(InsufficientStockError):
            sell_cart_fefo(
                items=[(other, 3), (self.product, 99)],
                user=self.pharmacist,
            )
        # Confirm transaction rolled back `other` deduction too!
        self.assertEqual(other.sellable_stock, 5)

    def test_stock_movement_immutability_and_adjustment_rules(self):
        batch, mv = receive_stock(
            product=self.product,
            supplier=self.supplier,
            batch_number='B-ADJ',
            expiry_date=self.today + timedelta(days=90),
            quantity=10,
            cost_price=Decimal('4.00'),
            user=self.pharmacist,
        )
        # Append-only ledger cannot be edited or deleted
        mv.quantity_delta = 999
        with self.assertRaises(ValidationError):
            mv.save()
        with self.assertRaises(ValidationError):
            mv.delete()

        # Adjustment requires reason
        with self.assertRaises(InventoryError):
            adjust_stock(batch=batch, quantity_delta=-2, reason_category='', user=self.pharmacist)

        # Cannot adjust below zero
        with self.assertRaises(InventoryError):
            adjust_stock(batch=batch, quantity_delta=-11, reason_category='Damage', user=self.pharmacist)

        adjust_stock(
            batch=batch,
            quantity_delta=-3,
            reason_category='Damage',
            reason_detail='Water leak',
            user=self.pharmacist,
        )
        self.assertEqual(batch.quantity, 7)

    def test_expiry_write_off_and_stock_take_workflow(self):
        b_exp, _ = receive_stock(
            product=self.product,
            supplier=self.supplier,
            batch_number='B-OLD',
            expiry_date=self.today - timedelta(days=2),
            quantity=6,
            cost_price=Decimal('5.00'),
            user=self.owner,
            allow_expired=True,
        )
        b_ok, _ = receive_stock(
            product=self.product,
            supplier=self.supplier,
            batch_number='B-OK',
            expiry_date=self.today + timedelta(days=45),
            quantity=20,
            cost_price=Decimal('5.00'),
            user=self.owner,
        )

        # Write off expired batch
        write_off_expired_batch(batch=b_exp, user=self.pharmacist)
        self.assertEqual(b_exp.quantity, 0)

        # Stock take finds 18 physical units instead of 20
        st = create_stock_take(title='Spot Check', user=self.pharmacist)
        line = st.lines.get(batch=b_ok)
        self.assertEqual(line.system_quantity, 20)
        finalize_stock_take(
            stock_take=st,
            counts_by_line_id={line.pk: 18},
            reasons_by_line_id={line.pk: 'Missing 2 strips on shelf'},
            user=self.pharmacist,
        )
        st.refresh_from_db()
        self.assertEqual(st.status, StockTake.Status.COMPLETED)
        self.assertEqual(b_ok.quantity, 18)
        self.assertTrue(AuditLog.objects.filter(action='STOCK_TAKE_COMPLETE', entity_id=str(st.pk)).exists())

    def test_reports_and_excel_pdf_exports(self):
        receive_stock(
            product=self.product,
            supplier=self.supplier,
            batch_number='B-30',
            expiry_date=self.today + timedelta(days=20),
            quantity=8,  # <= reorder_level 10 -> triggers low stock too
            cost_price=Decimal('5.00'),
            user=self.owner,
        )
        sell_product_fefo(product=self.product, quantity=3, user=self.pharmacist, reference='POS-1')

        self.client.force_login(self.owner)
        for report_type in ['stock_value', 'low_stock', 'expiry', 'movers', 'movement_history']:
            res_html = self.client.get(reverse('report_detail', args=[report_type]))
            self.assertEqual(res_html.status_code, 200)

            res_xlsx = self.client.get(reverse('report_detail', args=[report_type]) + '?export=xlsx')
            self.assertEqual(res_xlsx.status_code, 200)
            wb = openpyxl.load_workbook(io.BytesIO(res_xlsx.content))
            self.assertGreaterEqual(len(wb.active['A']), 1)

            res_pdf = self.client.get(reverse('report_detail', args=[report_type]) + '?export=pdf')
            self.assertEqual(res_pdf.status_code, 200)
            self.assertTrue(res_pdf.content.startswith(b'%PDF-'))

    def test_no_browser_storage_and_no_cache_headers(self):
        self.client.force_login(self.owner)
        res = self.client.get(reverse('dashboard'))
        self.assertEqual(res.status_code, 200)
        self.assertIn('no-store', res.headers.get('Cache-Control', ''))
        self.assertEqual(res.headers.get('Pragma'), 'no-cache')
        html = res.content.decode('utf-8')
        self.assertNotIn('localStorage', html)
        self.assertNotIn('sessionStorage', html)
        self.assertNotIn('indexedDB', html)

    @override_settings(SYNC_API_TOKEN='super-secret-sync-token', SYNC_NODE_NAME='test-hub')
    def test_sync_api_auth_and_roundtrip_idempotency(self):
        # Missing / invalid token rejected
        self.assertEqual(self.client.get(reverse('api_sync_health')).status_code, 403)
        self.assertEqual(
            self.client.get(
                reverse('api_sync_health'),
                HTTP_AUTHORIZATION='Bearer wrong-token',
            ).status_code,
            403,
        )

        # Valid token succeeds
        auth_headers = {'HTTP_AUTHORIZATION': 'Bearer super-secret-sync-token'}
        health = self.client.get(reverse('api_sync_health'), **auth_headers)
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()['node_name'], 'test-hub')

        receive_stock(
            product=self.product,
            supplier=self.supplier,
            batch_number='B-SYNC-1',
            expiry_date=self.today + timedelta(days=90),
            quantity=12,
            cost_price=Decimal('4.00'),
            user=self.owner,
        )
        exported = export_changes()
        self.assertEqual(len(exported['stock_movements']), 1)

        # Simulate another offline node pushing a new sale movement for the same batch
        remote_movement_sid = str(uuid.uuid4())
        push_payload = {
            'users': exported['users'],
            'suppliers': exported['suppliers'],
            'products': exported['products'],
            'batches': exported['batches'],
            'stock_movements': [
                {
                    'sync_id': remote_movement_sid,
                    'product_sync_id': str(self.product.sync_id),
                    'batch_sync_id': exported['batches'][0]['sync_id'],
                    'movement_type': StockMovement.MovementType.SOLD,
                    'quantity_delta': -5,
                    'unit_price': '10.00',
                    'reason': '',
                    'reference': 'OFFLINE-POS-1',
                    'performed_by_sync_id': str(self.pharmacist.sync_id),
                    'created_at': timezone.now().isoformat(),
                }
            ],
            'stock_takes': [],
            'stock_take_lines': [],
            'audit_logs': [],
        }

        push_res = self.client.post(
            reverse('api_sync_push'),
            data=json.dumps(push_payload),
            content_type='application/json',
            **auth_headers,
        )
        self.assertEqual(push_res.status_code, 200)
        self.assertEqual(self.product.current_stock, 7)

        # Pushing the exact same payload again must be idempotent (no duplicate deduction)
        push_res_2 = self.client.post(
            reverse('api_sync_push'),
            data=json.dumps(push_payload),
            content_type='application/json',
            **auth_headers,
        )
        self.assertEqual(push_res_2.status_code, 200)
        self.assertEqual(push_res_2.json()['stats']['stock_movements']['skipped'], 1)
        self.assertEqual(self.product.current_stock, 7)

        # Pull returns both movements
        pull_res = self.client.get(reverse('api_sync_pull'), **auth_headers)
        self.assertEqual(pull_res.status_code, 200)
        self.assertEqual(len(pull_res.json()['stock_movements']), 2)

    def test_sync_offline_graceful_fallback_and_owner_ui(self):
        # Pharmacist cannot access sync dashboard
        self.client.force_login(self.pharmacist)
        self.assertEqual(self.client.get(reverse('sync_status')).status_code, 403)

        # Owner can access sync dashboard
        self.client.force_login(self.owner)
        res = self.client.get(reverse('sync_status'))
        self.assertEqual(res.status_code, 200)

        # Unreachable remote sets OFFLINE status cleanly without raising
        result = sync_with_remote(remote_url='http://127.0.0.1:9', token='secret', timeout=1)
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], SyncState.Status.OFFLINE)
        self.assertEqual(SyncState.get_solo().last_sync_status, SyncState.Status.OFFLINE)

    def test_best_fitting_database_selection_by_mode(self):
        from pharmacy_project.settings import build_database_config

        db_default, mode_default = build_database_config({})
        self.assertEqual(mode_default, 'offline')
        self.assertEqual(db_default['ENGINE'], 'django.db.backends.sqlite3')

        db_online, mode_online = build_database_config({'APP_MODE': 'online'})
        self.assertEqual(mode_online, 'online')
        self.assertEqual(db_online['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(db_online['CONN_MAX_AGE'], 60)

        db_url, mode_url = build_database_config({'DATABASE_URL': 'postgres://u:p@db.example:5432/pharm'})
        self.assertEqual(mode_url, 'online')
        self.assertEqual(db_url['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(db_url['NAME'], 'pharm')

        db_supa, mode_supa = build_database_config({
            'DATABASE_URL': 'postgresql://postgres.abc:secret@aws-0-eu-central-1.pooler.supabase.com:6543/postgres'
        })
        self.assertEqual(mode_supa, 'online')
        self.assertEqual(db_supa['OPTIONS']['sslmode'], 'require')
        self.assertTrue(db_supa['DISABLE_SERVER_SIDE_CURSORS'])
        self.assertEqual(db_supa['CONN_MAX_AGE'], 0)

        # Placeholder DATABASE_URL falls back cleanly to offline SQLite
        db_placeholder, mode_placeholder = build_database_config({
            'APP_MODE': 'offline',
            'DATABASE_URL': 'postgresql://postgres.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com:6543/postgres',
        })
        self.assertEqual(mode_placeholder, 'offline')
        self.assertEqual(db_placeholder['ENGINE'], 'django.db.backends.sqlite3')

    def test_health_check_mobile_nav_and_safe_redirects(self):
        health = self.client.get(reverse('health_check'))
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()['status'], 'ok')
        self.assertTrue(health.json()['db_ok'])

        # Open redirect via ?next= is blocked on login
        res_login = self.client.post(
            reverse('login') + '?next=https://evil.example/phish',
            {'identifier': 'owner@test.local', 'password': 'Secret123!'},
        )
        self.assertRedirects(res_login, reverse('dashboard'))

        # Navigation includes PWA manifest and excludes removed Stock Take, Adjustments, Movement Log, and Audit Log pages
        dash = self.client.get(reverse('dashboard'))
        self.assertContains(dash, 'manifest.json')
        self.assertNotContains(dash, 'Stock Take')
        self.assertNotContains(dash, 'Adjustments &amp; Returns')
        self.assertNotContains(dash, 'Movement Log')
        self.assertNotContains(dash, 'Audit Log')
        for removed_path in ('/stock-take/', '/stock/adjust/', '/stock/movements/', '/audit-log/'):
            self.assertEqual(self.client.get(removed_path).status_code, 404)

        # Invalid date filters in movement_history report degrade cleanly without 500 error
        res_bad_date = self.client.get(
            reverse('report_detail', args=['movement_history']) + '?date_from=not-a-date'
        )
        self.assertEqual(res_bad_date.status_code, 200)

    def test_pwa_service_worker_backup_download_and_cloud_backup(self):
        from inventory.cloud_backup import upload_backup_to_cloud_storage

        # Service worker served at root with scope header and zero browser storage
        sw = self.client.get(reverse('service_worker'))
        self.assertEqual(sw.status_code, 200)
        self.assertEqual(sw.headers.get('Service-Worker-Allowed'), '/')
        sw_body = sw.content.decode('utf-8')
        self.assertNotIn('localStorage', sw_body)
        self.assertNotIn('indexedDB', sw_body)

        # Pharmacist cannot download backups or access cloud settings
        self.client.force_login(self.pharmacist)
        self.assertEqual(self.client.get(reverse('download_backup')).status_code, 403)

        # Owner can download a clean SQLite backup snapshot
        self.client.force_login(self.owner)
        dl = self.client.get(reverse('download_backup'))
        self.assertEqual(dl.status_code, 200)
        self.assertTrue(dl.content.startswith(b'SQLite format 3\x00'))

        # Owner can save cloud storage & sync settings from UI
        save_res = self.client.post(
            reverse('sync_status'),
            {
                'action': 'save_settings',
                'auto_backup_enabled': '1',
                'backup_interval_minutes': '10',
                's3_endpoint_url': 'https://example.r2.cloudflarestorage.com',
                's3_bucket': 'pharmacy-backups',
                's3_region': 'auto',
                's3_prefix': 'daily/',
                's3_access_key': 'AKIAEXAMPLE',
                's3_secret_key': 'super-secret-key',
                'remote_url': 'http://127.0.0.1:9',
                'api_token': 'sync-token-123',
            },
        )
        self.assertRedirects(save_res, reverse('sync_status'))
        state = SyncState.get_solo()
        self.assertEqual(state.s3_bucket, 'pharmacy-backups')
        self.assertEqual(state.api_token, 'sync-token-123')

        # Auto cloud backup compresses SQLite snapshot & skips unchanged state on 2nd run
        captured = {}

        def fake_put(**kwargs):
            captured.update(kwargs)
            return 200, 'https://example.r2.cloudflarestorage.com/pharmacy-backups/' + kwargs['object_key']

        with patch('inventory.cloud_backup.s3_put_object', side_effect=fake_put):
            res1 = upload_backup_to_cloud_storage(force=False)
            self.assertTrue(res1['ok'])
            self.assertFalse(res1['skipped'])
            raw_db = gzip.decompress(captured['data'])
            self.assertTrue(raw_db.startswith(b'SQLite format 3\x00'))

            res2 = upload_backup_to_cloud_storage(force=False)
            self.assertTrue(res2['ok'])
            self.assertTrue(res2['skipped'])

    def test_install_page_tunnel_sharing_and_reset_default_user(self):
        from django.core.management import call_command
        from inventory.tunnel import get_active_tunnel

        # Public /install/ page renders without login and contains zero browser storage
        res_install = self.client.get(reverse('install_app'))
        self.assertEqual(res_install.status_code, 200)
        install_html = res_install.content.decode('utf-8')
        self.assertIn('manifest.json', install_html)
        self.assertNotIn('localStorage', install_html)
        self.assertNotIn('sessionStorage', install_html)
        self.assertNotIn('indexedDB', install_html)

        # Owner can start and stop a live HTTPS share link from /sync/
        self.client.force_login(self.owner)
        with patch('inventory.views.start_tunnel', return_value={
            'ok': True,
            'url': 'https://demo-pharmacy.trycloudflare.com',
            'provider': 'cloudflared',
            'pid': 99999,
            'message': 'Live HTTPS share link ready',
        }) as mock_start:
            res_start = self.client.post(reverse('sync_status'), {'action': 'start_tunnel'})
            self.assertRedirects(res_start, reverse('sync_status'))
            mock_start.assert_called_once()

        with patch('inventory.views.get_active_tunnel', return_value={
            'active': True,
            'url': 'https://demo-pharmacy.trycloudflare.com',
            'provider': 'cloudflared',
            'port': 8000,
            'pid': 99999,
            'started_at': None,
        }):
            res_sync = self.client.get(reverse('sync_status'))
            self.assertContains(res_sync, 'https://demo-pharmacy.trycloudflare.com/install/')

        with patch('inventory.views.stop_tunnel', return_value=True) as mock_stop:
            res_stop = self.client.post(reverse('sync_status'), {'action': 'stop_tunnel'})
            self.assertRedirects(res_stop, reverse('sync_status'))
            mock_stop.assert_called_once()

        # Non-active tunnel returns clean inactive state
        with patch.dict('os.environ', {'SHARE_PUBLIC_URL': 'https://share.example.com'}):
            self.assertTrue(get_active_tunnel()['active'])
            self.assertEqual(get_active_tunnel()['url'], 'https://share.example.com')

        # reset_default_user clears everything and creates one default Admin
        receive_stock(
            product=self.product,
            supplier=self.supplier,
            batch_number='B-RESET-1',
            expiry_date=self.today + timedelta(days=60),
            quantity=5,
            cost_price=Decimal('2.00'),
            user=self.owner,
        )
        self.assertGreater(User.objects.count(), 1)
        self.assertEqual(Product.objects.count(), 1)

        call_command('reset_default_user')

        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(Product.objects.count(), 0)
        self.assertEqual(Supplier.objects.count(), 0)
        self.assertEqual(Batch.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)
        default_admin = User.objects.get()
        self.assertEqual(default_admin.email, 'admin@pharmacy.local')
        self.assertTrue(default_admin.is_owner)

        self.client.logout()
        login_res = self.client.post(
            reverse('login'),
            {'identifier': 'admin@pharmacy.local', 'password': 'Password123!'},
        )
        self.assertRedirects(login_res, reverse('dashboard'))
