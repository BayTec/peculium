from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


def _normalize_decimal(value):
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value.quantize(Decimal("0.01"))
    if isinstance(value, float):
        raise ValueError("Float money values are not permitted.")
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Invalid decimal money value.") from exc


def _format_german_decimal(amount):
    sign = "-" if amount < 0 else ""
    abs_amount = abs(amount)
    formatted = f"{abs_amount:.2f}"
    integer_part, decimal_part = formatted.split(".")
    grouped = []
    while len(integer_part) > 3:
        grouped.append(integer_part[-3:])
        integer_part = integer_part[:-3]
    grouped.append(integer_part)
    grouped_int = ".".join(reversed(grouped))
    return sign, f"{grouped_int},{decimal_part}"


@register.filter
def eur(value):
    amount = _normalize_decimal(value)
    if amount is None:
        return "—"
    sign, number = _format_german_decimal(amount)
    return f"{sign}{number}€"


@register.filter
def signed_eur(value):
    amount = _normalize_decimal(value)
    if amount is None:
        return "—"
    sign, number = _format_german_decimal(amount)
    if amount > 0:
        sign = "+"
    return f"{sign}{number}€"
