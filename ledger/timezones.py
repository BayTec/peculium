from datetime import datetime, timezone as datetime_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError

from ledger.models import DisplayTimezonePreference


def validate_display_timezone(value):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError({"timezone": "A valid IANA timezone is required."})
    value = value.strip()
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValidationError({"timezone": "Unknown IANA timezone."})
    return value


def set_display_timezone(value):
    value = validate_display_timezone(value)
    preference, _ = DisplayTimezonePreference.objects.update_or_create(
        pk=1,
        defaults={"timezone": value},
    )
    return preference


def get_display_timezone():
    preference = DisplayTimezonePreference.objects.filter(pk=1).first()
    return preference.timezone if preference is not None else "UTC"


def to_display_timezone(value, *, timezone_name=None):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValidationError({"datetime": "A timezone-aware datetime is required."})
    if timezone_name is None:
        timezone_name = get_display_timezone()
    timezone_name = validate_display_timezone(timezone_name)
    return value.astimezone(datetime_timezone.utc).astimezone(ZoneInfo(timezone_name))
