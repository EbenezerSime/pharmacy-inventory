from datetime import timedelta

from django.conf import settings
from django.utils import timezone


def pharmacy_context(request):
    """Expose pharmacy branding, currency, runtime mode, and live alert counts to templates."""
    app_mode = getattr(settings, 'APP_MODE', 'offline')
    ctx = {
        'PHARMACY_NAME': getattr(settings, 'PHARMACY_NAME', 'CarePlus Community Pharmacy'),
        'CURRENCY_SYMBOL': getattr(settings, 'CURRENCY_SYMBOL', 'GH₵'),
        'APP_MODE': app_mode,
        'SYNC_CONFIGURED': bool(
            getattr(settings, 'SYNC_REMOTE_URL', '') and getattr(settings, 'SYNC_API_TOKEN', '')
        ),
        'alert_badge_count': 0,
    }
    user = getattr(request, 'user', None)
    if user and user.is_authenticated:
        from .models import Batch, Product

        today = timezone.localdate()
        in_90 = today + timedelta(days=90)
        products = Product.objects.with_stock(as_of=today).filter(is_active=True)
        low_count = sum(1 for p in products if p.sellable_stock <= p.reorder_level)
        expiry_count = (
            Batch.objects.with_quantity()
            .filter(annotated_quantity__gt=0, expiry_date__lte=in_90)
            .count()
        )
        ctx['alert_badge_count'] = low_count + expiry_count
        ctx['low_alert_count'] = low_count
        ctx['expiry_alert_count'] = expiry_count
    return ctx
