from decimal import Decimal

from django import template
from django.conf import settings

register = template.Library()


@register.filter
def currency(value):
    symbol = getattr(settings, 'CURRENCY_SYMBOL', 'GH₵')
    if value is None:
        value = Decimal('0.00')
    try:
        num = Decimal(value)
    except Exception:
        return f'{symbol}0.00'
    return f'{symbol}{num:,.2f}'


@register.filter
def abs_val(value):
    try:
        return abs(int(value))
    except Exception:
        return value
