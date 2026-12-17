from datetime import date
from decimal import Decimal
import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone


class UserManager(BaseUserManager):
    """Custom manager supporting users identified by email or phone."""

    def create_user(self, name, email=None, phone=None, password=None, role='PHARMACIST', **extra_fields):
        email = self.normalize_email(email) if email else None
        if email == '':
            email = None
        phone = phone.strip() if phone else None
        if phone == '':
            phone = None

        if not email and not phone:
            raise ValueError('A user must have either an email address or a phone number.')
        if not name or not name.strip():
            raise ValueError('A user must have a name.')

        user = self.model(
            name=name.strip(),
            email=email,
            phone=phone,
            role=role,
            **extra_fields,
        )
        user.set_password(password)
        user.full_clean()
        user.save(using=self._db)
        return user

    def create_superuser(self, name, email=None, phone=None, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        return self.create_user(
            name=name,
            email=email,
            phone=phone,
            password=password,
            role=User.Role.OWNER,
            **extra_fields,
        )


class User(AbstractBaseUser, PermissionsMixin):
    """Pharmacy staff account with role-based permissions."""

    class Role(models.TextChoices):
        OWNER = 'OWNER', 'Admin'
        PHARMACIST = 'PHARMACIST', 'Pharmacist'

    name = models.CharField(max_length=150)
    email = models.EmailField(unique=True, null=True, blank=True)
    phone = models.CharField(max_length=32, unique=True, null=True, blank=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.PHARMACIST)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)
    sync_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['name']

    class Meta:
        ordering = ['name', 'id']

    def clean(self):
        super().clean()
        if self.email == '':
            self.email = None
        if self.phone is not None:
            self.phone = self.phone.strip() or None
        if not self.email and not self.phone:
            raise ValidationError('Provide at least an email address or a phone number.')

    def save(self, *args, **kwargs):
        if self.email == '':
            self.email = None
        if self.phone is not None:
            self.phone = self.phone.strip() or None
        super().save(*args, **kwargs)

    @property
    def identifier(self):
        return self.email or self.phone or f'user-{self.pk}'

    @property
    def is_owner(self):
        return self.role == self.Role.OWNER or self.is_superuser

    @property
    def is_pharmacist(self):
        return self.role == self.Role.PHARMACIST

    @property
    def can_manage_users(self):
        return self.is_owner

    @property
    def can_view_costs(self):
        return self.is_owner

    @property
    def can_manage_stock(self):
        return self.is_owner or self.role == self.Role.PHARMACIST

    @property
    def can_view_reports(self):
        return self.is_owner or self.role == self.Role.PHARMACIST

    def __str__(self):
        return f'{self.name} ({self.get_role_display()})'


class Supplier(models.Model):
    """Medication supplier / distributor."""

    name = models.CharField(max_length=150, unique=True)
    contact = models.CharField(max_length=255, help_text='Phone, email, or contact person')
    terms = models.CharField(max_length=255, blank=True, default='', help_text='Payment or delivery terms')
    is_active = models.BooleanField(default=True)
    sync_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class ProductQuerySet(models.QuerySet):
    """Annotated querysets computing live stock strictly from StockMovement."""

    def with_stock(self, as_of=None):
        today = as_of or timezone.localdate()
        return self.annotate(
            annotated_total_stock=Coalesce(Sum('movements__quantity_delta'), Value(0)),
            annotated_sellable_stock=Coalesce(
                Sum(
                    'movements__quantity_delta',
                    filter=Q(movements__batch__expiry_date__gt=today),
                ),
                Value(0),
            ),
        )


class Product(models.Model):
    """Master product catalog entry (no mutable stock field; derived from movements)."""

    class Unit(models.TextChoices):
        TABLET = 'tablet', 'Tablet'
        BOTTLE = 'bottle', 'Bottle'
        STRIP = 'strip', 'Strip'
        CAPSULE = 'capsule', 'Capsule'
        BOX = 'box', 'Box'
        TUBE = 'tube', 'Tube'
        VIAL = 'vial', 'Vial'
        SACHET = 'sachet', 'Sachet'

    name = models.CharField(max_length=200, db_index=True)
    generic_name = models.CharField(max_length=200, blank=True, default='', db_index=True)
    category = models.CharField(max_length=100, db_index=True)
    unit = models.CharField(max_length=20, choices=Unit.choices, default=Unit.TABLET)
    barcode = models.CharField(max_length=64, unique=True, null=True, blank=True)
    reorder_level = models.PositiveIntegerField(default=10)
    selling_price = models.DecimalField(max_digits=12, decimal_places=2)
    is_active = models.BooleanField(default=True)
    sync_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ['name']

    def clean(self):
        super().clean()
        if self.barcode is not None:
            self.barcode = self.barcode.strip() or None
        if self.selling_price is not None and self.selling_price < Decimal('0.00'):
            raise ValidationError({'selling_price': 'Selling price cannot be negative.'})

    def save(self, *args, **kwargs):
        if self.barcode is not None:
            self.barcode = self.barcode.strip() or None
        super().save(*args, **kwargs)

    @property
    def current_stock(self):
        if hasattr(self, 'annotated_total_stock'):
            return int(self.annotated_total_stock or 0)
        return int(
            self.movements.aggregate(total=Coalesce(Sum('quantity_delta'), Value(0)))['total']
        )

    @property
    def sellable_stock(self):
        if hasattr(self, 'annotated_sellable_stock'):
            return int(self.annotated_sellable_stock or 0)
        today = timezone.localdate()
        return int(
            self.movements.filter(batch__expiry_date__gt=today).aggregate(
                total=Coalesce(Sum('quantity_delta'), Value(0))
            )['total']
        )

    @property
    def stock_status(self):
        qty = self.sellable_stock
        if qty <= 0:
            return 'OUT_OF_STOCK'
        if qty <= self.reorder_level:
            return 'LOW_STOCK'
        return 'IN_STOCK'

    def __str__(self):
        return f'{self.name} ({self.get_unit_display()})'


class BatchQuerySet(models.QuerySet):
    """Annotated querysets computing batch quantity strictly from StockMovement."""

    def with_quantity(self):
        return self.annotate(
            annotated_quantity=Coalesce(Sum('movements__quantity_delta'), Value(0))
        )

    def fefo_available(self, as_of=None):
        today = as_of or timezone.localdate()
        return (
            self.with_quantity()
            .filter(expiry_date__gt=today, annotated_quantity__gt=0)
            .order_by('expiry_date', 'created_at', 'id')
        )


class Batch(models.Model):
    """Inventory batch with per-batch expiry date and cost price."""

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='batches')
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='batches',
    )
    batch_number = models.CharField(max_length=80)
    expiry_date = models.DateField(db_index=True)
    cost_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    sync_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = BatchQuerySet.as_manager()

    class Meta:
        unique_together = [('product', 'batch_number')]
        ordering = ['expiry_date', 'created_at', 'id']
        verbose_name_plural = 'Batches'

    @property
    def quantity(self):
        if hasattr(self, 'annotated_quantity'):
            return int(self.annotated_quantity or 0)
        return int(
            self.movements.aggregate(total=Coalesce(Sum('quantity_delta'), Value(0)))['total']
        )

    def days_until_expiry(self, as_of: date | None = None) -> int:
        today = as_of or timezone.localdate()
        return (self.expiry_date - today).days

    def expiry_bucket(self, as_of: date | None = None) -> str:
        days = self.days_until_expiry(as_of=as_of)
        if days <= 0:
            return 'EXPIRED'
        if days <= 30:
            return 'EXPIRING_30'
        if days <= 60:
            return 'EXPIRING_60'
        if days <= 90:
            return 'EXPIRING_90'
        return 'OK'

    @property
    def is_expired(self):
        return self.days_until_expiry() <= 0

    def __str__(self):
        return f'{self.product.name} | Batch {self.batch_number} (Exp: {self.expiry_date})'


class StockMovement(models.Model):
    """Append-only stock ledger. Every stock quantity comes from summing these records."""

    class MovementType(models.TextChoices):
        RECEIVED = 'RECEIVED', 'Received'
        SOLD = 'SOLD', 'Sold'
        ADJUSTED = 'ADJUSTED', 'Adjusted'
        EXPIRED = 'EXPIRED', 'Expired Write-off'
        RETURNED = 'RETURNED', 'Returned'

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='movements')
    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name='movements')
    movement_type = models.CharField(max_length=20, choices=MovementType.choices, db_index=True)
    quantity_delta = models.IntegerField()
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    reason = models.CharField(max_length=255, blank=True, default='')
    reference = models.CharField(max_length=100, blank=True, default='', db_index=True)
    performed_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='stock_movements',
    )
    sync_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['batch', 'created_at']),
            models.Index(fields=['product', 'movement_type', 'created_at']),
        ]

    def clean(self):
        super().clean()
        if self.quantity_delta == 0:
            raise ValidationError({'quantity_delta': 'Quantity change cannot be zero.'})
        if self.batch_id and self.product_id and self.batch.product_id != self.product_id:
            raise ValidationError('Movement product must match the selected batch product.')
        if self.movement_type == self.MovementType.ADJUSTED and not (self.reason or '').strip():
            raise ValidationError({'reason': 'A reason is required for stock adjustments.'})

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError('StockMovement records are immutable and cannot be modified.')
        if self.batch_id and not self.product_id:
            self.product_id = self.batch.product_id
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('StockMovement records are immutable and cannot be deleted.')

    def __str__(self):
        sign = '+' if self.quantity_delta > 0 else ''
        return f'{self.movement_type} {sign}{self.quantity_delta} {self.product.name} ({self.batch.batch_number})'


class StockTake(models.Model):
    """Physical inventory count session compared against system batch quantities."""

    class Status(models.TextChoices):
        DRAFT = 'DRAFT', 'In Progress'
        COMPLETED = 'COMPLETED', 'Completed'

    title = models.CharField(max_length=150)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True, default='')
    conducted_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='stock_takes')
    sync_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']

    @property
    def total_variance(self):
        return sum((line.variance for line in self.lines.all()), 0)

    def __str__(self):
        return f'{self.title} ({self.get_status_display()})'


class StockTakeLine(models.Model):
    """Individual batch count line inside a StockTake."""

    stock_take = models.ForeignKey(StockTake, on_delete=models.CASCADE, related_name='lines')
    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name='stock_take_lines')
    system_quantity = models.IntegerField()
    physical_quantity = models.IntegerField(null=True, blank=True)
    reason = models.CharField(max_length=255, blank=True, default='')
    adjustment_movement = models.OneToOneField(
        StockMovement,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='stock_take_line',
    )
    sync_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('stock_take', 'batch')]
        ordering = ['batch__product__name', 'batch__expiry_date', 'id']

    @property
    def variance(self):
        if self.physical_quantity is None:
            return 0
        return self.physical_quantity - self.system_quantity


class AuditLog(models.Model):
    """Audit trail recording who changed what and when."""

    actor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs',
    )
    action = models.CharField(max_length=50, db_index=True)
    entity_type = models.CharField(max_length=50, db_index=True)
    entity_id = models.CharField(max_length=64, blank=True, default='')
    summary = models.CharField(max_length=255)
    changes = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    sync_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        actor_name = self.actor.name if self.actor else 'System'
        return f'[{self.created_at:%Y-%m-%d %H:%M}] {actor_name}: {self.summary}'


class SyncState(models.Model):
    """Server-side synchronization and cloud backup state."""

    class Status(models.TextChoices):
        IDLE = 'IDLE', 'Not Synced Yet'
        OK = 'OK', 'Synced'
        OFFLINE = 'OFFLINE', 'Remote Unreachable (Offline)'
        ERROR = 'ERROR', 'Sync Error'

    node_id = models.UUIDField(default=uuid.uuid4, editable=False)
    remote_url = models.CharField(max_length=255, blank=True, default='')
    api_token = models.CharField(max_length=255, blank=True, default='')
    auto_backup_enabled = models.BooleanField(default=True)
    backup_interval_minutes = models.PositiveIntegerField(default=15)

    # S3-compatible Cloud Object Storage backup settings (AWS S3, Cloudflare R2, Supabase Storage, B2)
    s3_endpoint_url = models.CharField(max_length=255, blank=True, default='')
    s3_bucket = models.CharField(max_length=120, blank=True, default='')
    s3_region = models.CharField(max_length=64, blank=True, default='auto')
    s3_access_key = models.CharField(max_length=255, blank=True, default='')
    s3_secret_key = models.CharField(max_length=255, blank=True, default='')
    s3_prefix = models.CharField(max_length=120, blank=True, default='pharmacy-backups/')

    last_pushed_at = models.DateTimeField(null=True, blank=True)
    last_pulled_at = models.DateTimeField(null=True, blank=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.IDLE,
    )
    last_sync_summary = models.TextField(blank=True, default='')

    last_cloud_backup_at = models.DateTimeField(null=True, blank=True)
    last_cloud_backup_status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.IDLE,
    )
    last_cloud_backup_summary = models.TextField(blank=True, default='')
    last_cloud_backup_key = models.CharField(max_length=255, blank=True, default='')
    last_backup_fingerprint = models.CharField(max_length=64, blank=True, default='')

    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def get_solo(cls):
        obj = cls.objects.order_by('id').first()
        if obj is None:
            obj = cls.objects.create()
        return obj

    def __str__(self):
        return f'SyncState ({self.last_sync_status})'
