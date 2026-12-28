from decimal import Decimal

from django.db.models import Sum

from ledger.models import ActualBankBalanceSnapshot, LedgerEntry
from ledger.validations import validate_currency


def _decimal_total(value):
    return value if value is not None else Decimal("0.00")


def bucket_balance(bucket, *, currency="EUR"):
    currency = validate_currency(currency)
    total = LedgerEntry.objects.filter(
        bucket=bucket,
        bucket__bank_account__currency=currency,
    ).aggregate(total=Sum("amount"))["total"]
    return _decimal_total(total)


def account_calculated_balance(account, *, currency="EUR"):
    currency = validate_currency(currency)
    total = LedgerEntry.objects.filter(
        bucket__bank_account=account,
        bucket__bank_account__currency=currency,
    ).aggregate(total=Sum("amount"))["total"]
    return _decimal_total(total)


def account_latest_snapshot(account):
    return (
        ActualBankBalanceSnapshot.objects.filter(bank_account=account)
        .order_by("-taken_at", "-pk")
        .first()
    )


def system_total(*, currency="EUR"):
    currency = validate_currency(currency)
    total = LedgerEntry.objects.filter(
        bucket__bank_account__currency=currency,
    ).aggregate(total=Sum("amount"))["total"]
    return _decimal_total(total)


def bucket_read_model(bucket, *, currency="EUR"):
    currency = validate_currency(currency)
    balance = bucket_balance(bucket, currency=currency)
    warnings = []
    if balance < 0:
        warnings.append("Overspending: bucket balance is negative.")
    return {
        "id": bucket.pk,
        "name": bucket.name,
        "currency": currency,
        "archived": bucket.archived,
        "balance": balance,
        "warnings": warnings,
        "entries": list(bucket.entries.all().order_by("date", "created_at", "pk")),
    }


def account_read_model(account, *, currency="EUR"):
    currency = validate_currency(currency)
    calculated = account_calculated_balance(account, currency=currency)
    snapshot = account_latest_snapshot(account)
    actual = snapshot.actual_balance if snapshot is not None else None
    gap = actual - calculated if actual is not None else None
    warnings = []
    if calculated < 0:
        warnings.append("Overdraft: account calculated balance is negative.")
    buckets = [
        bucket_read_model(bucket, currency=currency)
        for bucket in account.buckets.all().order_by("created_at", "pk")
    ]
    entries = list(
        LedgerEntry.objects.filter(bucket__bank_account=account).order_by(
            "date", "created_at", "pk"
        )
    )
    return {
        "id": account.pk,
        "name": account.name,
        "currency": currency,
        "archived": account.archived,
        "calculated_balance": calculated,
        "actual_balance": actual,
        "gap": gap,
        "warnings": warnings,
        "buckets": buckets,
        "entries": entries,
    }
