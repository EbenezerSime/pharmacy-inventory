from decimal import Decimal

from django import forms
from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Batch, Product, Supplier, User
from .services import ADJUSTMENT_REASONS


class EmailOrPhoneLoginForm(forms.Form):
    identifier = forms.CharField(
        label='Email or Phone',
        widget=forms.TextInput(
            attrs={'placeholder': 'owner@pharmacy.local or +15550100', 'autofocus': True}
        ),
    )
    password = forms.CharField(
        label='Password',
        widget=forms.PasswordInput(attrs={'placeholder': 'Enter password'}),
    )

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user_cache = None
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        identifier = (cleaned.get('identifier') or '').strip()
        password = cleaned.get('password')
        if identifier and password:
            self.user_cache = authenticate(self.request, username=identifier, password=password)
            if self.user_cache is None:
                raise ValidationError('Invalid email/phone or password, or account is inactive.')
        return cleaned

    def get_user(self):
        return self.user_cache


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            'name',
            'generic_name',
            'category',
            'unit',
            'barcode',
            'reorder_level',
            'selling_price',
            'is_active',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'e.g. Amoxicillin 500mg'}),
            'generic_name': forms.TextInput(attrs={'placeholder': 'e.g. Amoxicillin Trihydrate'}),
            'category': forms.TextInput(attrs={'placeholder': 'e.g. Antibiotics'}),
            'barcode': forms.TextInput(attrs={'placeholder': 'Optional EAN/UPC barcode'}),
        }


class SupplierForm(forms.ModelForm):
    class Meta:
        model = Supplier
        fields = ['name', 'contact', 'terms', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'Supplier company name'}),
            'contact': forms.TextInput(attrs={'placeholder': 'Phone, email, or contact person'}),
            'terms': forms.TextInput(attrs={'placeholder': 'e.g. Net 30, COD'}),
        }


class ReceiveStockForm(forms.Form):
    product = forms.ModelChoiceField(queryset=Product.objects.filter(is_active=True).order_by('name'))
    supplier = forms.ModelChoiceField(
        queryset=Supplier.objects.filter(is_active=True).order_by('name'),
        required=False,
        empty_label='— Select supplier (optional) —',
    )
    batch_number = forms.CharField(max_length=80, widget=forms.TextInput(attrs={'placeholder': 'e.g. AMX-2027-01'}))
    expiry_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    quantity = forms.IntegerField(min_value=1, widget=forms.NumberInput(attrs={'min': 1}))
    cost_price = forms.DecimalField(
        min_value=Decimal('0.00'),
        max_digits=12,
        decimal_places=2,
        initial=Decimal('0.00'),
    )
    reference = forms.CharField(
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Delivery note / Invoice ref'}),
    )
    notes = forms.CharField(
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Optional receiving remarks'}),
    )

    def clean_expiry_date(self):
        exp = self.cleaned_data['expiry_date']
        if exp <= timezone.localdate():
            raise ValidationError('Expiry date must be in the future when receiving stock.')
        return exp


class StockAdjustmentForm(forms.Form):
    DIRECTION_CHOICES = [
        ('DECREASE', 'Decrease Stock (-)'),
        ('INCREASE', 'Increase Stock (+)'),
    ]

    batch = forms.ModelChoiceField(
        queryset=Batch.objects.select_related('product').order_by('product__name', 'expiry_date')
    )
    direction = forms.ChoiceField(choices=DIRECTION_CHOICES, initial='DECREASE')
    quantity = forms.IntegerField(min_value=1, widget=forms.NumberInput(attrs={'min': 1}))
    reason_category = forms.ChoiceField(choices=ADJUSTMENT_REASONS)
    reason_detail = forms.CharField(
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Explain what happened (recommended)'}),
    )
    reference = forms.CharField(
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Optional reference'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['batch'].label_from_instance = (
            lambda b: f'{b.product.name} | Batch {b.batch_number} (Exp {b.expiry_date}, Qty: {b.quantity})'
        )


class StockReturnForm(forms.Form):
    DIRECTION_CHOICES = [
        ('CUSTOMER_RETURN', 'Customer Return (+ into batch)'),
        ('SUPPLIER_RETURN', 'Return to Supplier (- out of batch)'),
    ]

    batch = forms.ModelChoiceField(
        queryset=Batch.objects.select_related('product').order_by('product__name', 'expiry_date')
    )
    direction = forms.ChoiceField(choices=DIRECTION_CHOICES, initial='CUSTOMER_RETURN')
    quantity = forms.IntegerField(min_value=1, widget=forms.NumberInput(attrs={'min': 1}))
    reason = forms.CharField(
        max_length=200,
        widget=forms.TextInput(attrs={'placeholder': 'Reason for return (required)'}),
    )
    reference = forms.CharField(max_length=100, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['batch'].label_from_instance = (
            lambda b: f'{b.product.name} | Batch {b.batch_number} (Exp {b.expiry_date}, Qty: {b.quantity})'
        )


class StockTakeCreateForm(forms.Form):
    title = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={'placeholder': 'e.g. Monthly Full Count - Dec 2026'}),
    )
    category = forms.CharField(
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': 'Leave blank for all categories'}),
    )
    include_zero = forms.BooleanField(
        required=False,
        initial=False,
        label='Include zero-quantity batches',
    )
    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional notes'}),
    )


class UserCreateForm(forms.ModelForm):
    password = forms.CharField(
        min_length=6,
        widget=forms.PasswordInput(attrs={'placeholder': 'Minimum 6 characters'}),
    )

    class Meta:
        model = User
        fields = ['name', 'email', 'phone', 'role', 'is_active']

    def clean(self):
        cleaned = super().clean()
        email = (cleaned.get('email') or '').strip() or None
        phone = (cleaned.get('phone') or '').strip() or None
        cleaned['email'] = email
        cleaned['phone'] = phone
        if not email and not phone:
            raise ValidationError('Provide at least an email address or a phone number.')
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data['password'])
        if commit:
            user.save()
        return user


class UserEditForm(forms.ModelForm):
    new_password = forms.CharField(
        required=False,
        min_length=6,
        label='Reset Password (optional)',
        widget=forms.PasswordInput(attrs={'placeholder': 'Leave blank to keep existing password'}),
    )

    class Meta:
        model = User
        fields = ['name', 'email', 'phone', 'role', 'is_active']

    def clean(self):
        cleaned = super().clean()
        email = (cleaned.get('email') or '').strip() or None
        phone = (cleaned.get('phone') or '').strip() or None
        cleaned['email'] = email
        cleaned['phone'] = phone
        if not email and not phone:
            raise ValidationError('Provide at least an email address or a phone number.')
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        new_pw = self.cleaned_data.get('new_password')
        if new_pw:
            user.set_password(new_pw)
        if commit:
            user.save()
        return user
