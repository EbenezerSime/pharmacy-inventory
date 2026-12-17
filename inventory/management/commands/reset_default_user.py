from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models.signals import post_migrate

from inventory.models import (
    AuditLog,
    Batch,
    StockMovement,
    StockTake,
    StockTakeLine,
    Supplier,
    SyncState,
    Product,
    User,
)


class Command(BaseCommand):
    help = (
        'Clear all existing users, sessions, inventory, and logs, '
        'and create one clean default Admin user.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--name', default='Pharmacy Admin', help='Default Admin display name')
        parser.add_argument('--email', default='admin@pharmacy.local', help='Default Admin email')
        parser.add_argument('--phone', default=None, help='Optional default Admin phone number')
        parser.add_argument('--password', default='Password123!', help='Default Admin password')

    @transaction.atomic
    def handle(self, *args, **options):
        from django.contrib.sessions.models import Session

        Session.objects.all().delete()
        AuditLog.objects.all().delete()
        StockTakeLine.objects.all().delete()
        StockTake.objects.all().delete()
        StockMovement.objects.all().delete()
        Batch.objects.all().delete()
        Product.objects.all().delete()
        Supplier.objects.all().delete()
        SyncState.objects.all().delete()
        User.objects.all().delete()

        admin = User.objects.create_superuser(
            name=options['name'],
            email=options['email'],
            phone=options['phone'],
            password=options['password'],
        )
        self.stdout.write(self.style.SUCCESS('Cleared all existing data and users.'))
        self.stdout.write(
            self.style.SUCCESS(
                f"Created default Admin account: {admin.email or admin.phone} (role: {admin.get_role_display()})"
            )
        )
