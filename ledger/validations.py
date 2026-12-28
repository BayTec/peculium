from datetime import date as date_type, datetime, timezone as datetime_timezone
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils import timezone


MONEY_QUANTUM = Decimal("0.01")
MONEY_MAX_DIGITS = 19
SUPPORTED_CURRENCY = "EUR"


def validate_currency(currency, *, field="currency"):
    if not isinstance(currency, str):
        raise ValidationError({field: "Currency must be EUR."})
    normalized = currency.strip().upper()
    if normalized != SUPPORTED_CURRENCY:
        raise ValidationError({field: "Only EUR is supported."})
    return normalized


def validate_utc_datetime(value, *, field="taken_at"):
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValidationError({field: "A timezone-aware datetime is required."})
    return value.astimezone(datetime_timezone.utc)


def validate_name(name, *, field="name"):
    if not isinstance(name, str):
        raise ValidationError({field: "Name must be text."})
    normalized = name.strip()
    if not normalized:
        raise ValidationError({field: "Name must not be blank."})
    if len(normalized) > 100:
        raise ValidationError({field: "Name must be at most 100 characters."})
    return normalized


def validate_label(value, *, field="label"):
    if not isinstance(value, str):
        raise ValidationError({field: "Label must be text."})
    normalized = value.strip()
    if not normalized:
        raise ValidationError({field: "Label must not be blank."})
    if len(normalized) > 255:
        raise ValidationError({field: "Label must be at most 255 characters."})
    return normalized


def validate_note(value, *, field="note"):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError({field: "Note must be text."})
    return value.strip()


def validate_date(value, *, field="date"):
    if value is None:
        return timezone.now().date()
    if isinstance(value, datetime) or not isinstance(value, date_type):
        raise ValidationError({field: "A valid calendar date is required."})
    return value


def validate_amount(amount, *, field="amount", allow_zero=False):
    if not isinstance(amount, Decimal):
        raise ValidationError({field: "Amount must be a Decimal value."})
    if not amount.is_finite():
        raise ValidationError({field: "Amount must be finite."})
    if amount.as_tuple().exponent < -2:
        raise ValidationError({field: "Amount must have at most two decimal places."})
    try:
        normalized = amount.quantize(MONEY_QUANTUM)
    except InvalidOperation:
        raise ValidationError({field: "Amount is outside the supported range."})
    if len(normalized.as_tuple().digits) > MONEY_MAX_DIGITS:
        raise ValidationError({field: "Amount exceeds the supported range."})
    if not allow_zero and normalized == 0:
        raise ValidationError({field: "Amount must not be zero."})
    return normalized
