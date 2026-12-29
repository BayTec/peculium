import calendar
from datetime import date as date_type, datetime, timedelta

from django.core.exceptions import ValidationError

FREQUENCY_DAILY = "daily"
FREQUENCY_WEEKLY = "weekly"
FREQUENCY_MONTHLY = "monthly"
FREQUENCY_YEARLY = "yearly"

FREQUENCIES = (
    FREQUENCY_DAILY,
    FREQUENCY_WEEKLY,
    FREQUENCY_MONTHLY,
    FREQUENCY_YEARLY,
)

MONTHLY_DAY_ANCHOR = "anchor"
MONTHLY_DAY_FIRST = "first"
MONTHLY_DAY_LAST = "last"

MONTHLY_DAY_RULES = (
    MONTHLY_DAY_ANCHOR,
    MONTHLY_DAY_FIRST,
    MONTHLY_DAY_LAST,
)


def _require_date(value, *, field="date"):
    if isinstance(value, datetime) or not isinstance(value, date_type):
        raise ValidationError({field: "A valid calendar date is required."})
    return value


def _require_frequency(frequency, *, field="frequency"):
    if not isinstance(frequency, str) or frequency not in FREQUENCIES:
        raise ValidationError(
            {field: "Frequency must be daily, weekly, monthly, or yearly."}
        )
    return frequency


def _require_monthly_day_rule(value, *, field="monthly_day_rule"):
    if not isinstance(value, str) or value not in MONTHLY_DAY_RULES:
        raise ValidationError(
            {field: "Monthly day rule must be anchor, first, or last."}
        )
    return value


def days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _monthly_day_for(
    year: int,
    month: int,
    *,
    anchor_date: date_type,
    monthly_day_rule: str,
) -> int:
    if monthly_day_rule == MONTHLY_DAY_FIRST:
        return 1
    if monthly_day_rule == MONTHLY_DAY_LAST:
        return days_in_month(year, month)
    return min(anchor_date.day, days_in_month(year, month))


def next_occurrence_date(
    current_date: date_type,
    *,
    frequency: str,
    anchor_date: date_type,
    monthly_day_rule: str = MONTHLY_DAY_ANCHOR,
) -> date_type:
    current_date = _require_date(current_date, field="current_date")
    anchor_date = _require_date(anchor_date, field="anchor_date")
    frequency = _require_frequency(frequency)
    monthly_day_rule = _require_monthly_day_rule(monthly_day_rule)

    if frequency == FREQUENCY_DAILY:
        return current_date + timedelta(days=1)
    if frequency == FREQUENCY_WEEKLY:
        return current_date + timedelta(days=7)
    if frequency == FREQUENCY_MONTHLY:
        year = current_date.year
        month = current_date.month + 1
        if month > 12:
            year += 1
            month = 1
        day = _monthly_day_for(
            year,
            month,
            anchor_date=anchor_date,
            monthly_day_rule=monthly_day_rule,
        )
        return date_type(year, month, day)
    # FREQUENCY_YEARLY
    year = current_date.year + 1
    month = anchor_date.month
    day = min(anchor_date.day, days_in_month(year, month))
    return date_type(year, month, day)


def iter_due_dates(
    next_run_date: date_type | None,
    *,
    as_of_date: date_type,
    frequency: str,
    anchor_date: date_type,
    end_date: date_type | None = None,
    monthly_day_rule: str = MONTHLY_DAY_ANCHOR,
):
    as_of_date = _require_date(as_of_date, field="as_of_date")
    anchor_date = _require_date(anchor_date, field="anchor_date")
    frequency = _require_frequency(frequency)
    monthly_day_rule = _require_monthly_day_rule(monthly_day_rule)
    if end_date is not None:
        end_date = _require_date(end_date, field="end_date")
    if next_run_date is None:
        return
    current = _require_date(next_run_date, field="next_run_date")
    while current <= as_of_date and (end_date is None or current <= end_date):
        yield current
        current = next_occurrence_date(
            current,
            frequency=frequency,
            anchor_date=anchor_date,
            monthly_day_rule=monthly_day_rule,
        )


def is_scheduled_date(
    target_date: date_type,
    *,
    start_date: date_type,
    frequency: str,
    end_date: date_type | None = None,
    monthly_day_rule: str = MONTHLY_DAY_ANCHOR,
) -> bool:
    target_date = _require_date(target_date, field="target_date")
    start_date = _require_date(start_date, field="start_date")
    frequency = _require_frequency(frequency)
    monthly_day_rule = _require_monthly_day_rule(monthly_day_rule)
    if end_date is not None:
        end_date = _require_date(end_date, field="end_date")

    if target_date < start_date:
        return False
    if end_date is not None and target_date > end_date:
        return False

    if frequency == FREQUENCY_DAILY:
        return True
    if frequency == FREQUENCY_WEEKLY:
        return (target_date - start_date).days % 7 == 0
    if frequency == FREQUENCY_MONTHLY:
        expected_day = _monthly_day_for(
            target_date.year,
            target_date.month,
            anchor_date=start_date,
            monthly_day_rule=monthly_day_rule,
        )
        return target_date.day == expected_day
    # FREQUENCY_YEARLY
    if target_date.month != start_date.month:
        return False
    expected_day = min(
        start_date.day,
        days_in_month(target_date.year, target_date.month),
    )
    return target_date.day == expected_day


def first_occurrence_on_or_after(
    start_date: date_type,
    *,
    target_date: date_type,
    frequency: str,
    end_date: date_type | None = None,
    monthly_day_rule: str = MONTHLY_DAY_ANCHOR,
) -> date_type | None:
    start_date = _require_date(start_date, field="start_date")
    target_date = _require_date(target_date, field="target_date")
    frequency = _require_frequency(frequency)
    monthly_day_rule = _require_monthly_day_rule(monthly_day_rule)
    if end_date is not None:
        end_date = _require_date(end_date, field="end_date")

    if end_date is not None and end_date < start_date:
        return None

    if frequency == FREQUENCY_MONTHLY and monthly_day_rule != MONTHLY_DAY_ANCHOR:
        effective_target = max(start_date, target_date)
        year = effective_target.year
        month = effective_target.month
        day = _monthly_day_for(
            year,
            month,
            anchor_date=start_date,
            monthly_day_rule=monthly_day_rule,
        )
        candidate = date_type(year, month, day)
        if candidate < effective_target:
            month += 1
            if month > 12:
                year += 1
                month = 1
            day = _monthly_day_for(
                year,
                month,
                anchor_date=start_date,
                monthly_day_rule=monthly_day_rule,
            )
            candidate = date_type(year, month, day)
        if end_date is not None and candidate > end_date:
            return None
        return candidate

    if target_date <= start_date:
        return start_date

    if frequency == FREQUENCY_DAILY:
        candidate = target_date
    elif frequency == FREQUENCY_WEEKLY:
        diff = (target_date - start_date).days
        remainder = diff % 7
        candidate = (
            target_date
            if remainder == 0
            else target_date + timedelta(days=7 - remainder)
        )
    elif frequency == FREQUENCY_MONTHLY:
        year = target_date.year
        month = target_date.month
        day = min(start_date.day, days_in_month(year, month))
        candidate = date_type(year, month, day)
        if candidate < target_date:
            month += 1
            if month > 12:
                year += 1
                month = 1
            candidate = date_type(
                year, month, min(start_date.day, days_in_month(year, month))
            )
    else:
        # FREQUENCY_YEARLY
        year = target_date.year
        month = start_date.month
        candidate = date_type(
            year, month, min(start_date.day, days_in_month(year, month))
        )
        if candidate < target_date:
            year += 1
            candidate = date_type(
                year, month, min(start_date.day, days_in_month(year, month))
            )

    if end_date is not None and candidate > end_date:
        return None
    return candidate
