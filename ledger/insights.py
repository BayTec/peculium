import calendar
import re
from collections import defaultdict
from datetime import date as date_type, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db.models import Sum

from ledger.models import LedgerEntry, utc_today
from ledger.selectors import _fetch_transfer_legs_by_group, bucket_balance
from ledger.validations import validate_currency

ZERO = Decimal("0.00")
PERCENT_QUANTUM = Decimal("0.1")
MONEY_QUANTUM = Decimal("0.01")

VALID_PERIOD_PRESETS = ("month", "last_3m", "last_6m", "last_12m", "ytd", "custom")
VALID_ENTRY_TYPES = ("all", "expense", "income", "external", "transfer")
VALID_ARCHIVE_SCOPES = ("all", "active", "archived")

_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_PRESET_MONTH_COUNTS = {
    "last_3m": 3,
    "last_6m": 6,
    "last_12m": 12,
}


def _decimal_total(value):
    return value if value is not None else ZERO


def _month_bounds(year, month):
    last_day = calendar.monthrange(year, month)[1]
    return date_type(year, month, 1), date_type(year, month, last_day)


def _shift_month(year, month, delta_months):
    index = year * 12 + (month - 1) + delta_months
    return index // 12, (index % 12) + 1


def _format_month_str(year, month):
    return f"{year:04d}-{month:02d}"


def _format_month_short(year, month):
    return f"{calendar.month_abbr[month]} {year % 100:02d}"


def _format_month_label(year, month):
    return f"{calendar.month_name[month]} {year}"


def _parse_month_str(value):
    if not isinstance(value, str):
        raise ValidationError({"month": "Enter a month in YYYY-MM format."})
    match = _MONTH_RE.match(value.strip())
    if not match:
        raise ValidationError({"month": "Enter a month in YYYY-MM format."})
    year = int(match.group(1))
    month = int(match.group(2))
    if year < 1 or not (1 <= month <= 12):
        raise ValidationError({"month": "Enter a valid calendar month (YYYY-MM)."})
    return year, month


def _validate_date_range(start_date, end_date, *, start_field="start_date", end_field="end_date"):
    if not isinstance(start_date, date_type):
        raise ValidationError({start_field: "A valid start date is required."})
    if not isinstance(end_date, date_type):
        raise ValidationError({end_field: "A valid end date is required."})
    if start_date > end_date:
        raise ValidationError({end_field: "End date must be on or after the start date."})


def _validate_months_window(months):
    if isinstance(months, bool) or not isinstance(months, int) or months < 1 or months > 24:
        raise ValidationError({"months": "Trend window must be between 1 and 24 months."})
    return months


def _quantize_money(value):
    return value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _quantize_pct(numerator, denominator):
    if denominator == ZERO:
        return None
    return ((numerator / denominator) * Decimal("100")).quantize(
        PERCENT_QUANTUM, rounding=ROUND_HALF_UP
    )


def resolve_period(
    preset="month",
    *,
    month=None,
    start_date=None,
    end_date=None,
    today=None,
):
    current = utc_today() if today is None else today
    preset = (preset or "month").strip().lower()
    if preset not in VALID_PERIOD_PRESETS:
        raise ValidationError({"preset": f"Unsupported period preset: {preset!r}."})

    month_str = None
    prev_month = None
    next_month = None

    if preset == "month":
        if month:
            year, month_num = _parse_month_str(month)
        else:
            year, month_num = current.year, current.month
        period_start, period_end = _month_bounds(year, month_num)
        prev_year, prev_month_num = _shift_month(year, month_num, -1)
        next_year, next_month_num = _shift_month(year, month_num, 1)
        compare_start, compare_end = _month_bounds(prev_year, prev_month_num)
        month_str = _format_month_str(year, month_num)
        prev_month = _format_month_str(prev_year, prev_month_num)
        next_month = _format_month_str(next_year, next_month_num)
        label = _format_month_label(year, month_num)
    elif preset in _PRESET_MONTH_COUNTS:
        count = _PRESET_MONTH_COUNTS[preset]
        start_y, start_m = _shift_month(current.year, current.month, -(count - 1))
        period_start, _ = _month_bounds(start_y, start_m)
        _, period_end = _month_bounds(current.year, current.month)
        cmp_start_y, cmp_start_m = _shift_month(start_y, start_m, -count)
        cmp_end_y, cmp_end_m = _shift_month(start_y, start_m, -1)
        compare_start, _ = _month_bounds(cmp_start_y, cmp_start_m)
        _, compare_end = _month_bounds(cmp_end_y, cmp_end_m)
        label = f"Last {count} months ({_format_month_short(start_y, start_m)} – {_format_month_short(current.year, current.month)})"
    elif preset == "ytd":
        period_start = date_type(current.year, 1, 1)
        period_end = current
        prev_year = current.year - 1
        compare_start = date_type(prev_year, 1, 1)
        prev_last_day = min(current.day, calendar.monthrange(prev_year, current.month)[1])
        compare_end = date_type(prev_year, current.month, prev_last_day)
        label = f"Year to date ({current.year})"
    else:
        _validate_date_range(start_date, end_date)
        period_start = start_date
        period_end = end_date
        days = (period_end - period_start).days + 1
        compare_end = period_start - timedelta(days=1)
        compare_start = compare_end - timedelta(days=days - 1)
        label = f"{period_start.isoformat()} – {period_end.isoformat()}"

    return {
        "preset": preset,
        "label": label,
        "start_date": period_start,
        "end_date": period_end,
        "compare_start": compare_start,
        "compare_end": compare_end,
        "month_str": month_str,
        "prev_month": prev_month,
        "next_month": next_month,
    }


def _aggregate_external_entries(start_date, end_date, *, currency):
    entries = list(
        LedgerEntry.objects.filter(
            bucket__bank_account__currency=currency,
            transfer_group__isnull=True,
            date__gte=start_date,
            date__lte=end_date,
        ).select_related("bucket__bank_account")
    )
    income = ZERO
    spending = ZERO
    by_bucket = defaultdict(
        lambda: {
            "bucket": None,
            "income": ZERO,
            "spending": ZERO,
            "entry_count": 0,
        }
    )
    for entry in entries:
        info = by_bucket[entry.bucket_id]
        info["bucket"] = entry.bucket
        info["entry_count"] += 1
        if entry.amount > ZERO:
            income += entry.amount
            info["income"] += entry.amount
        else:
            abs_amount = abs(entry.amount)
            spending += abs_amount
            info["spending"] += abs_amount
    return {
        "income": income,
        "spending": spending,
        "net": income - spending,
        "entry_count": len(entries),
        "by_bucket": by_bucket,
    }


def period_summary(
    start_date,
    end_date,
    *,
    currency="EUR",
    compare_start=None,
    compare_end=None,
):
    currency = validate_currency(currency)
    _validate_date_range(start_date, end_date)

    has_comparison = compare_start is not None or compare_end is not None
    if has_comparison:
        _validate_date_range(
            compare_start,
            compare_end,
            start_field="compare_start",
            end_field="compare_end",
        )

    current_agg = _aggregate_external_entries(start_date, end_date, currency=currency)
    transfer_count = (
        LedgerEntry.objects.filter(
            bucket__bank_account__currency=currency,
            transfer_group__isnull=False,
            date__gte=start_date,
            date__lte=end_date,
        )
        .values("transfer_group")
        .distinct()
        .count()
    )

    prev_agg = None
    if has_comparison:
        prev_agg = _aggregate_external_entries(
            compare_start, compare_end, currency=currency
        )

    bucket_ids = list(current_agg["by_bucket"].keys())
    current_balances = {}
    if bucket_ids:
        current_balances = {
            row["bucket_id"]: _decimal_total(row["total"])
            for row in LedgerEntry.objects.filter(
                bucket_id__in=bucket_ids,
                bucket__bank_account__currency=currency,
            )
            .values("bucket_id")
            .annotate(total=Sum("amount"))
        }

    total_spending = current_agg["spending"]
    bucket_breakdown = []
    for bucket_id, info in current_agg["by_bucket"].items():
        bucket_obj = info["bucket"]
        account_obj = bucket_obj.bank_account
        b_spending = info["spending"]
        b_income = info["income"]
        share_pct = (
            Decimal("0.0")
            if total_spending == ZERO
            else ((b_spending / total_spending) * Decimal("100")).quantize(
                PERCENT_QUANTUM, rounding=ROUND_HALF_UP
            )
        )
        prev_spending = None
        spending_delta = None
        if prev_agg is not None:
            prev_info = prev_agg["by_bucket"].get(bucket_id)
            prev_spending = prev_info["spending"] if prev_info is not None else ZERO
            spending_delta = b_spending - prev_spending
        bucket_breakdown.append(
            {
                "bucket": bucket_obj,
                "bucket_id": bucket_id,
                "bucket_name": bucket_obj.name,
                "account": account_obj,
                "account_name": account_obj.name,
                "archived": bool(bucket_obj.archived or account_obj.archived),
                "bucket_archived": bucket_obj.archived,
                "account_archived": account_obj.archived,
                "external_spending": b_spending,
                "external_income": b_income,
                "net_external": b_income - b_spending,
                "entry_count": info["entry_count"],
                "spending_share_pct": share_pct,
                "previous_spending": prev_spending,
                "spending_delta": spending_delta,
                "current_balance": current_balances.get(bucket_id, ZERO),
            }
        )

    bucket_breakdown.sort(
        key=lambda row: (
            -row["external_spending"],
            -row["external_income"],
            row["account_name"].lower(),
            row["bucket_name"].lower(),
            row["bucket_id"],
        )
    )

    income = current_agg["income"]
    spending = current_agg["spending"]
    net = current_agg["net"]
    savings_rate = _quantize_pct(net, income)

    return {
        "currency": currency,
        "start_date": start_date,
        "end_date": end_date,
        "external_income": income,
        "external_spending": spending,
        "net_savings": net,
        "savings_rate": savings_rate,
        "external_entry_count": current_agg["entry_count"],
        "transfer_count": transfer_count,
        "has_comparison": has_comparison,
        "compare_start": compare_start,
        "compare_end": compare_end,
        "previous_income": prev_agg["income"] if prev_agg is not None else None,
        "previous_spending": prev_agg["spending"] if prev_agg is not None else None,
        "previous_net": prev_agg["net"] if prev_agg is not None else None,
        "income_delta": income - prev_agg["income"] if prev_agg is not None else None,
        "spending_delta": spending - prev_agg["spending"] if prev_agg is not None else None,
        "net_delta": net - prev_agg["net"] if prev_agg is not None else None,
        "bucket_breakdown": bucket_breakdown,
    }


def _month_window_keys(end_month, months, today=None):
    months = _validate_months_window(months)
    if end_month is None:
        current = utc_today() if today is None else today
        end_year, end_m = current.year, current.month
    else:
        end_year, end_m = end_month
        if not (1 <= end_m <= 12):
            raise ValidationError({"end_month": "Month must be between 1 and 12."})
    keys = []
    for offset in range(-(months - 1), 1):
        keys.append(_shift_month(end_year, end_m, offset))
    return keys


def monthly_cashflow_trend(
    *,
    end_month=None,
    months=6,
    currency="EUR",
    today=None,
):
    currency = validate_currency(currency)
    keys = _month_window_keys(end_month, months, today=today)
    first_start, _ = _month_bounds(*keys[0])
    _, last_end = _month_bounds(*keys[-1])

    opening_total = _decimal_total(
        LedgerEntry.objects.filter(
            bucket__bank_account__currency=currency,
            date__lt=first_start,
        ).aggregate(total=Sum("amount"))["total"]
    )

    by_month = {
        key: {
            "income": ZERO,
            "spending": ZERO,
            "system_delta": ZERO,
        }
        for key in keys
    }

    for entry_date, amount, transfer_group in LedgerEntry.objects.filter(
        bucket__bank_account__currency=currency,
        date__gte=first_start,
        date__lte=last_end,
    ).values_list("date", "amount", "transfer_group"):
        slot = by_month[(entry_date.year, entry_date.month)]
        slot["system_delta"] += amount
        if transfer_group is None:
            if amount > ZERO:
                slot["income"] += amount
            else:
                slot["spending"] += abs(amount)

    running_total = opening_total
    total_income = ZERO
    total_spending = ZERO
    rows = []
    for year, month_num in keys:
        slot = by_month[(year, month_num)]
        m_start, m_end = _month_bounds(year, month_num)
        income = slot["income"]
        spending = slot["spending"]
        net = income - spending
        running_total += slot["system_delta"]
        total_income += income
        total_spending += spending
        rows.append(
            {
                "year": year,
                "month": month_num,
                "month_str": _format_month_str(year, month_num),
                "short_label": _format_month_short(year, month_num),
                "label": _format_month_label(year, month_num),
                "month_start": m_start,
                "month_end": m_end,
                "external_income": income,
                "external_spending": spending,
                "net_savings": net,
                "ending_system_total": running_total,
            }
        )

    divisor = Decimal(len(keys))
    return {
        "currency": currency,
        "month_count": len(keys),
        "opening_system_total": opening_total,
        "months": rows,
        "total_income": total_income,
        "total_spending": total_spending,
        "total_net": total_income - total_spending,
        "average_income": _quantize_money(total_income / divisor),
        "average_spending": _quantize_money(total_spending / divisor),
    }


def bucket_trend(
    bucket,
    *,
    end_month=None,
    months=6,
    currency="EUR",
    today=None,
):
    currency = validate_currency(currency)
    if bucket.bank_account.currency != currency:
        raise ValidationError({"currency": "Bucket currency does not match requested currency."})

    keys = _month_window_keys(end_month, months, today=today)
    first_start, _ = _month_bounds(*keys[0])
    _, last_end = _month_bounds(*keys[-1])

    opening_balance = _decimal_total(
        LedgerEntry.objects.filter(
            bucket=bucket,
            date__lt=first_start,
        ).aggregate(total=Sum("amount"))["total"]
    )

    by_month = {
        key: {
            "external_spending": ZERO,
            "external_income": ZERO,
            "transfers_in": ZERO,
            "transfers_out": ZERO,
            "net_change": ZERO,
        }
        for key in keys
    }

    for entry_date, amount, transfer_group in LedgerEntry.objects.filter(
        bucket=bucket,
        date__gte=first_start,
        date__lte=last_end,
    ).values_list("date", "amount", "transfer_group"):
        slot = by_month[(entry_date.year, entry_date.month)]
        slot["net_change"] += amount
        if transfer_group is None:
            if amount > ZERO:
                slot["external_income"] += amount
            else:
                slot["external_spending"] += abs(amount)
        else:
            if amount > ZERO:
                slot["transfers_in"] += amount
            else:
                slot["transfers_out"] += abs(amount)

    running_balance = opening_balance
    total_spending = ZERO
    total_income = ZERO
    rows = []
    closing_balances = []
    for year, month_num in keys:
        slot = by_month[(year, month_num)]
        m_start, m_end = _month_bounds(year, month_num)
        running_balance += slot["net_change"]
        total_spending += slot["external_spending"]
        total_income += slot["external_income"]
        closing_balances.append(running_balance)
        rows.append(
            {
                "year": year,
                "month": month_num,
                "month_str": _format_month_str(year, month_num),
                "short_label": _format_month_short(year, month_num),
                "label": _format_month_label(year, month_num),
                "month_start": m_start,
                "month_end": m_end,
                "external_spending": slot["external_spending"],
                "external_income": slot["external_income"],
                "transfers_in": slot["transfers_in"],
                "transfers_out": slot["transfers_out"],
                "net_change": slot["net_change"],
                "closing_balance": running_balance,
                "has_negative_balance": running_balance < ZERO,
            }
        )

    divisor = Decimal(len(keys))
    average_spending = _quantize_money(total_spending / divisor)
    latest_spending = rows[-1]["external_spending"]
    return {
        "bucket": bucket,
        "currency": currency,
        "month_count": len(keys),
        "opening_balance": opening_balance,
        "months": rows,
        "total_spending": total_spending,
        "total_income": total_income,
        "average_monthly_spending": average_spending,
        "latest_spending": latest_spending,
        "latest_vs_average_delta": latest_spending - average_spending,
        "min_balance": min(closing_balances),
        "max_balance": max(closing_balances),
        "current_balance": bucket_balance(bucket, currency=currency),
    }


def _resolve_pk(value):
    if value is None:
        return None
    if hasattr(value, "pk"):
        return value.pk
    return value


def search_ledger_entries(
    *,
    q="",
    account=None,
    bucket=None,
    entry_type="all",
    date_from=None,
    date_to=None,
    user=None,
    archive_scope="all",
    currency="EUR",
):
    currency = validate_currency(currency)
    entry_type = (entry_type or "all").strip().lower()
    if entry_type not in VALID_ENTRY_TYPES:
        raise ValidationError({"entry_type": f"Unsupported entry type: {entry_type!r}."})
    archive_scope = (archive_scope or "all").strip().lower()
    if archive_scope not in VALID_ARCHIVE_SCOPES:
        raise ValidationError(
            {"archive_scope": f"Unsupported archive scope: {archive_scope!r}."}
        )
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValidationError({"date_to": "End date must be on or after the start date."})

    account_id = _resolve_pk(account)
    bucket_id = _resolve_pk(bucket)
    user_id = _resolve_pk(user)
    query = (q or "").strip().lower()

    entries_qs = LedgerEntry.objects.filter(
        bucket__bank_account__currency=currency,
    ).select_related("bucket__bank_account", "created_by", "updated_by")
    if date_from is not None:
        entries_qs = entries_qs.filter(date__gte=date_from)
    if date_to is not None:
        entries_qs = entries_qs.filter(date__lte=date_to)
    entries = list(entries_qs.order_by("-date", "-created_at", "-pk"))

    transfer_group_ids = {
        entry.transfer_group for entry in entries if entry.transfer_group is not None
    }
    legs_by_group = _fetch_transfer_legs_by_group(transfer_group_ids)

    seen_groups = set()
    rows = []

    external_count = 0
    transfer_count = 0
    external_income = ZERO
    external_spending = ZERO

    for entry in entries:
        if entry.transfer_group is None:
            entry_bucket = entry.bucket
            entry_account = entry_bucket.bank_account
            is_archived = bool(entry_bucket.archived or entry_account.archived)

            if entry_type == "transfer":
                continue
            if entry_type == "expense" and entry.amount >= ZERO:
                continue
            if entry_type == "income" and entry.amount <= ZERO:
                continue
            if account_id is not None and entry_account.pk != account_id:
                continue
            if bucket_id is not None and entry_bucket.pk != bucket_id:
                continue
            if user_id is not None and entry.created_by_id != user_id:
                continue
            if archive_scope == "active" and is_archived:
                continue
            if archive_scope == "archived" and not is_archived:
                continue
            if query:
                haystack = " ".join(
                    (
                        entry.label,
                        entry.note,
                        entry_bucket.name,
                        entry_account.name,
                    )
                ).lower()
                if query not in haystack:
                    continue

            external_count += 1
            if entry.amount > ZERO:
                external_income += entry.amount
                row_kind = "income"
            else:
                external_spending += abs(entry.amount)
                row_kind = "expense"

            rows.append(
                {
                    "is_transfer": False,
                    "is_cross_account": False,
                    "entry_kind": row_kind,
                    "amount_mode": "signed",
                    "entry": entry,
                    "transfer_group": None,
                    "date": entry.date,
                    "display_amount": entry.amount,
                    "amount": entry.amount,
                    "transfer_amount": None,
                    "label": entry.label,
                    "note": entry.note,
                    "bucket": entry_bucket,
                    "account": entry_account,
                    "source_bucket": None,
                    "destination_bucket": None,
                    "source_account": None,
                    "destination_account": None,
                    "is_archived": is_archived,
                    "created_by": entry.created_by,
                    "updated_by": entry.updated_by,
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                }
            )
            continue

        group = entry.transfer_group
        if group in seen_groups:
            continue
        seen_groups.add(group)

        legs = legs_by_group.get(group, [entry])
        source_leg = next((leg for leg in legs if leg.amount < ZERO), None)
        dest_leg = next((leg for leg in legs if leg.amount > ZERO), None)
        ref_leg = source_leg or dest_leg or entry

        src_bucket = source_leg.bucket if source_leg is not None else None
        dst_bucket = dest_leg.bucket if dest_leg is not None else None
        src_account = src_bucket.bank_account if src_bucket is not None else None
        dst_account = dst_bucket.bank_account if dst_bucket is not None else None
        is_cross_account = (
            src_account is not None
            and dst_account is not None
            and src_account.pk != dst_account.pk
        )
        transfer_amount = abs(ref_leg.amount)
        is_archived = any(
            leg.bucket.archived or leg.bucket.bank_account.archived for leg in legs
        )

        if entry_type in ("expense", "income", "external"):
            continue
        if account_id is not None:
            account_ids_in_group = {leg.bucket.bank_account_id for leg in legs}
            if account_id not in account_ids_in_group:
                continue
        if bucket_id is not None:
            bucket_ids_in_group = {leg.bucket_id for leg in legs}
            if bucket_id not in bucket_ids_in_group:
                continue
        if user_id is not None and ref_leg.created_by_id != user_id:
            continue
        if archive_scope == "active" and is_archived:
            continue
        if archive_scope == "archived" and not is_archived:
            continue
        if query:
            parts = ["transfer", ref_leg.note]
            if src_bucket is not None:
                parts.append(src_bucket.name)
            if dst_bucket is not None:
                parts.append(dst_bucket.name)
            if src_account is not None:
                parts.append(src_account.name)
            if dst_account is not None:
                parts.append(dst_account.name)
            haystack = " ".join(parts).lower()
            if query not in haystack:
                continue

        if bucket_id is not None:
            matched_leg = next((leg for leg in legs if leg.bucket_id == bucket_id), ref_leg)
            display_amount = matched_leg.amount
            amount_mode = "signed"
        elif account_id is not None:
            if is_cross_account:
                matched_leg = next(
                    (leg for leg in legs if leg.bucket.bank_account_id == account_id),
                    ref_leg,
                )
                display_amount = matched_leg.amount
                amount_mode = "signed"
            else:
                display_amount = ZERO
                amount_mode = "zero"
        else:
            display_amount = transfer_amount
            amount_mode = "magnitude"

        transfer_count += 1
        rows.append(
            {
                "is_transfer": True,
                "is_cross_account": is_cross_account,
                "entry_kind": "transfer",
                "amount_mode": amount_mode,
                "entry": ref_leg,
                "transfer_group": group,
                "date": ref_leg.date,
                "display_amount": display_amount,
                "amount": display_amount,
                "transfer_amount": transfer_amount,
                "label": "",
                "note": ref_leg.note,
                "bucket": src_bucket or dst_bucket,
                "account": src_account or dst_account,
                "source_bucket": src_bucket,
                "destination_bucket": dst_bucket,
                "source_account": src_account,
                "destination_account": dst_account,
                "is_archived": is_archived,
                "created_by": ref_leg.created_by,
                "updated_by": ref_leg.updated_by,
                "created_at": ref_leg.created_at,
                "updated_at": ref_leg.updated_at,
            }
        )

    return {
        "currency": currency,
        "rows": rows,
        "summary": {
            "total_count": len(rows),
            "external_count": external_count,
            "transfer_count": transfer_count,
            "external_income": external_income,
            "external_spending": external_spending,
            "net_external": external_income - external_spending,
        },
    }
