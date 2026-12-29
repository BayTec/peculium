from datetime import datetime

from django import template

from ledger import timezones

register = template.Library()


@register.filter
def display_datetime(value, tz_name=None):
    if value is None or value == "":
        return "—"
    if not isinstance(value, datetime):
        return str(value)
    converted = timezones.to_display_timezone(value, timezone_name=tz_name or None)
    return converted.strftime("%Y-%m-%d %H:%M %Z")
