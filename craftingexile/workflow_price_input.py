"""Faustus prices use whole currency units, without decimal or grouping marks."""
import re
from decimal import Decimal, ROUND_CEILING

from .windows import BackendError


def whole_price_amount(amount):
    text = str(amount)
    if not re.fullmatch(r'[0-9]{1,7}(?:\.[0-9]{1,3})?', text):
        raise ValueError('Invalid merchant price amount')
    value = Decimal(text)
    rounded = value.to_integral_value(rounding=ROUND_CEILING)
    if value <= 0 or rounded > 9999999:
        raise ValueError('Merchant price must be positive and below 10,000,000')
    return str(rounded)


def price_field_text(amount):
    if not re.fullmatch(r'[0-9]{1,7}', amount) or int(amount) <= 0:
        raise BackendError('Merchant price entry requires whole currency units; no input sent')
    return amount
