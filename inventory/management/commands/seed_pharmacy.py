from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from inventory.models import Batch, Product, StockMovement, Supplier, User
from inventory.services import (
    adjust_stock,
    create_stock_take,
    receive_stock,
    sell_product_fefo,
)


class Command(BaseCommand):
    help = 'Seed realistic demo data for the Pharmacy Inventory Management System.'

    @transaction.atomic
    def handle(self, *args, **options):
        if Product.objects.exists():
            self.stdout.write(self.style.WARNING('Database already contains products. Skipping seed.'))
            return

        owner = User.objects.filter(email='owner@pharmacy.local').first()
        if not owner:
            owner = User.objects.create_superuser(
                name='Dr. Maya Lin',
                email='owner@pharmacy.local',
                phone='+15550101',
                password='Password123!',
            )
        pharmacist = User.objects.filter(email='pharmacist@pharmacy.local').first()
        if not pharmacist:
            pharmacist = User.objects.create_user(
                name='Samuel Okafor',
                email='pharmacist@pharmacy.local',
                phone='+15550102',
                password='Password123!',
                role=User.Role.PHARMACIST,
            )

        s1 = Supplier.objects.create(
            name='MedCore Distributors',
            contact='orders@medcore.example | +1-555-0201',
            terms='Net 30',
        )
        s2 = Supplier.objects.create(
            name='Apex Pharma Supply',
            contact='supply@apexpharma.example | +1-555-0202',
            terms='Net 15',
        )
        s3 = Supplier.objects.create(
            name='GlobalHealth Wholesale',
            contact='sales@globalhealth.example | +1-555-0203',
            terms='COD',
        )

        today = timezone.localdate()

        catalog = [
            ('Amoxicillin 500mg', 'Amoxicillin Trihydrate', 'Antibiotics', 'strip', '890100000101', 20, '8.50', '5.10'),
            ('Paracetamol 500mg', 'Acetaminophen', 'Analgesics', 'strip', '890100000102', 40, '3.20', '1.60'),
            ('Ibuprofen 400mg', 'Ibuprofen', 'Analgesics', 'tablet', '890100000103', 100, '0.45', '0.20'),
            ('Cough Relief Syrup 100ml', 'Dextromethorphan / Guaifenesin', 'Respiratory', 'bottle', '890100000104', 15, '11.00', '6.80'),
            ('Metformin 850mg', 'Metformin HCl', 'Chronic Care', 'strip', '890100000105', 25, '6.75', '3.90'),
            ('Omeprazole 20mg', 'Omeprazole', 'Gastrointestinal', 'strip', '890100000106', 25, '7.40', '4.20'),
            ('ORS Hydration Salts', 'Oral Rehydration Salts', 'Hydration', 'sachet', '890100000107', 50, '1.25', '0.55'),
            ('Hydrocortisone Cream 1%', 'Hydrocortisone', 'Dermatology', 'tube', '890100000108', 12, '9.80', '5.50'),
            ('Azithromycin 250mg', 'Azithromycin', 'Antibiotics', 'strip', '890100000109', 15, '14.50', '9.00'),
            ('Vitamin D3 1000 IU', 'Cholecalciferol', 'Supplements', 'bottle', '890100000110', 10, '15.00', '8.20'),
        ]

        products = {}
        for name, generic, cat, unit, barcode, reorder, sell_p, cost_p in catalog:
            p = Product.objects.create(
                name=name,
                generic_name=generic,
                category=cat,
                unit=unit,
                barcode=barcode,
                reorder_level=reorder,
                selling_price=Decimal(sell_p),
            )
            products[name] = (p, Decimal(cost_p))

        # Multiple batches per product with varied expiry dates
        p_amox, c_amox = products['Amoxicillin 500mg']
        receive_stock(
            product=p_amox, supplier=s1, batch_number='AMX-2026A',
            expiry_date=today + timedelta(days=20), quantity=18, cost_price=c_amox,
            user=pharmacist, reference='INV-1001',
        )
        receive_stock(
            product=p_amox, supplier=s1, batch_number='AMX-2027B',
            expiry_date=today + timedelta(days=180), quantity=50, cost_price=c_amox,
            user=pharmacist, reference='INV-1004',
        )

        p_para, c_para = products['Paracetamol 500mg']
        receive_stock(
            product=p_para, supplier=s2, batch_number='PCM-045',
            expiry_date=today + timedelta(days=45), quantity=60, cost_price=c_para,
            user=owner, reference='INV-1002',
        )
        receive_stock(
            product=p_para, supplier=s2, batch_number='PCM-365',
            expiry_date=today + timedelta(days=365), quantity=80, cost_price=c_para,
            user=owner, reference='INV-1005',
        )

        p_ibu, c_ibu = products['Ibuprofen 400mg']
        receive_stock(
            product=p_ibu, supplier=s1, batch_number='IBU-080',
            expiry_date=today + timedelta(days=80), quantity=140, cost_price=c_ibu,
            user=pharmacist, reference='INV-1006',
        )

        p_cough, c_cough = products['Cough Relief Syrup 100ml']
        # One expired batch to demonstrate expired alert & write-off
        receive_stock(
            product=p_cough, supplier=s3, batch_number='CSY-EXP',
            expiry_date=today - timedelta(days=10), quantity=6, cost_price=c_cough,
            user=owner, reference='INV-0900', allow_expired=True,
        )
        # Low sellable stock (only 8 vs reorder 15)
        receive_stock(
            product=p_cough, supplier=s3, batch_number='CSY-NEW',
            expiry_date=today + timedelta(days=220), quantity=8, cost_price=c_cough,
            user=pharmacist, reference='INV-1007',
        )

        p_met, c_met = products['Metformin 850mg']
        receive_stock(
            product=p_met, supplier=s2, batch_number='MET-210',
            expiry_date=today + timedelta(days=210), quantity=45, cost_price=c_met,
            user=pharmacist, reference='INV-1008',
        )

        p_ome, c_ome = products['Omeprazole 20mg']
        receive_stock(
            product=p_ome, supplier=s1, batch_number='OME-025',
            expiry_date=today + timedelta(days=25), quantity=12, cost_price=c_ome,
            user=pharmacist, reference='INV-1009',
        )

        p_ors, c_ors = products['ORS Hydration Salts']
        receive_stock(
            product=p_ors, supplier=s3, batch_number='ORS-300',
            expiry_date=today + timedelta(days=300), quantity=120, cost_price=c_ors,
            user=pharmacist, reference='INV-1010',
        )

        # Azithromycin left at 0 stock (Out of Stock alert)
        # Hydrocortisone low stock
        p_hyd, c_hyd = products['Hydrocortisone Cream 1%']
        receive_stock(
            product=p_hyd, supplier=s2, batch_number='HYD-055',
            expiry_date=today + timedelta(days=55), quantity=7, cost_price=c_hyd,
            user=pharmacist, reference='INV-1011',
        )

        # Sample FEFO sales & adjustment
        sell_product_fefo(product=p_amox, quantity=12, user=pharmacist, reference='RX-5001')
        sell_product_fefo(product=p_para, quantity=25, user=pharmacist, reference='POS-5002')
        sell_product_fefo(product=p_ors, quantity=30, user=pharmacist, reference='POS-5003')

        ibu_batch = Batch.objects.get(batch_number='IBU-080')
        adjust_stock(
            batch=ibu_batch,
            quantity_delta=-5,
            reason_category='Damage',
            reason_detail='Blister pack crushed during shelving',
            user=pharmacist,
            reference='ADJ-101',
        )

        create_stock_take(
            title='Weekly Antibiotics & Analgesics Count',
            user=pharmacist,
            category='Antibiotics',
            notes='Routine weekly cycle count',
        )

        self.stdout.write(self.style.SUCCESS('Seeded demo pharmacy data successfully.'))
        self.stdout.write('Demo logins (password: Password123!):')
        self.stdout.write('  Admin:      owner@pharmacy.local      (or +15550101)')
        self.stdout.write('  Pharmacist: pharmacist@pharmacy.local (or +15550102)')
