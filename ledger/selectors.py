from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db.models import Sum

from ledger.models import ActualBankBalanceSnapshot, BankAccount, Bucket, LedgerEntry
from ledger.validations import validate_currency


def _decimal_total(value):
    return value if value is not None else Decimal("0.00")


def can_delete_account(account):
    return (
        not LedgerEntry.objects.filter(bucket__bank_account=account).exists()
        and not ActualBankBalanceSnapshot.objects.filter(bank_account=account).exists()
    )


def can_delete_bucket(bucket):
    return not LedgerEntry.objects.filter(bucket=bucket).exists()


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
        .select_related("created_by")
        .order_by("-taken_at", "-pk")
        .first()
    )


def account_snapshot_history(account):
    snapshots = list(
        ActualBankBalanceSnapshot.objects.filter(bank_account=account)
        .select_related("created_by")
        .order_by("-taken_at", "-pk")
    )
    rows = []
    for idx, snap in enumerate(snapshots):
        prev = snapshots[idx + 1] if idx + 1 < len(snapshots) else None
        previous_actual_balance = prev.actual_balance if prev is not None else None
        delta_from_previous = (
            snap.actual_balance - previous_actual_balance
            if previous_actual_balance is not None
            else None
        )
        rows.append(
            {
                "snapshot": snap,
                "id": snap.pk,
                "actual_balance": snap.actual_balance,
                "currency": snap.currency,
                "taken_at": snap.taken_at,
                "note": snap.note,
                "created_by": snap.created_by,
                "created_at": snap.created_at,
                "is_latest": idx == 0,
                "previous_actual_balance": previous_actual_balance,
                "delta_from_previous": delta_from_previous,
            }
        )
    return rows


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
        "latest_snapshot": snapshot,
        "actual_balance": actual,
        "gap": gap,
        "warnings": warnings,
        "buckets": buckets,
        "entries": entries,
    }


def dashboard_read_model(*, currency="EUR"):
    currency = validate_currency(currency)
    accounts = list(
        BankAccount.objects.filter(currency=currency).order_by("name", "pk")
    )
    buckets = list(
        Bucket.objects.filter(bank_account__currency=currency)
        .select_related("bank_account")
        .order_by("name", "pk")
    )

    bucket_totals = {
        row["bucket_id"]: _decimal_total(row["total"])
        for row in LedgerEntry.objects.filter(bucket__bank_account__currency=currency)
        .values("bucket_id")
        .annotate(total=Sum("amount"))
    }
    account_totals = {
        row["bucket__bank_account_id"]: _decimal_total(row["total"])
        for row in LedgerEntry.objects.filter(bucket__bank_account__currency=currency)
        .values("bucket__bank_account_id")
        .annotate(total=Sum("amount"))
    }
    accounts_with_entries = set(
        LedgerEntry.objects.filter(bucket__bank_account__currency=currency)
        .values_list("bucket__bank_account_id", flat=True)
        .distinct()
    )
    latest_snapshot_by_account = {}
    for snap in (
        ActualBankBalanceSnapshot.objects.filter(bank_account__currency=currency)
        .select_related("created_by")
        .order_by("-taken_at", "-pk")
    ):
        latest_snapshot_by_account.setdefault(snap.bank_account_id, snap)
    accounts_with_snapshots = set(latest_snapshot_by_account.keys())
    buckets_with_entries = set(bucket_totals.keys())

    buckets_by_account = defaultdict(list)
    for bucket in buckets:
        buckets_by_account[bucket.bank_account_id].append(bucket)

    active_accounts = []
    archived_accounts = []
    negative_warnings = []

    for account in accounts:
        calculated = account_totals.get(account.pk, Decimal("0.00"))
        account_warnings = []
        if calculated < 0:
            account_warnings.append("Overdraft: account calculated balance is negative.")
            negative_warnings.append(
                f"{account.name}: account balance is negative ({calculated} {currency})."
            )

        active_buckets = []
        archived_buckets = []
        for bucket in buckets_by_account[account.pk]:
            bal = bucket_totals.get(bucket.pk, Decimal("0.00"))
            bucket_warnings = []
            if bal < 0:
                bucket_warnings.append("Overspending: bucket balance is negative.")
                negative_warnings.append(
                    f"{account.name} / {bucket.name}: bucket balance is negative ({bal} {currency})."
                )
            item = {
                "bucket": bucket,
                "id": bucket.pk,
                "name": bucket.name,
                "archived": bucket.archived,
                "balance": bal,
                "warnings": bucket_warnings,
                "can_delete": bucket.pk not in buckets_with_entries,
            }
            if bucket.archived:
                archived_buckets.append(item)
            else:
                active_buckets.append(item)

        latest_snapshot = latest_snapshot_by_account.get(account.pk)
        actual_balance = (
            latest_snapshot.actual_balance if latest_snapshot is not None else None
        )
        gap = actual_balance - calculated if actual_balance is not None else None

        account_item = {
            "account": account,
            "id": account.pk,
            "name": account.name,
            "archived": account.archived,
            "calculated_balance": calculated,
            "latest_snapshot": latest_snapshot,
            "actual_balance": actual_balance,
            "gap": gap,
            "warnings": account_warnings,
            "can_delete": (
                account.pk not in accounts_with_entries
                and account.pk not in accounts_with_snapshots
            ),
            "active_buckets": active_buckets,
            "archived_buckets": archived_buckets,
        }
        if account.archived:
            archived_accounts.append(account_item)
        else:
            active_accounts.append(account_item)

    return {
        "currency": currency,
        "system_total": system_total(currency=currency),
        "active_accounts": active_accounts,
        "archived_accounts": archived_accounts,
        "has_negative_balances": bool(negative_warnings),
        "negative_warnings": negative_warnings,
    }


def _fetch_transfer_legs_by_group(group_ids):
    if not group_ids:
        return {}
    legs_by_group = defaultdict(list)
    legs = (
        LedgerEntry.objects.filter(transfer_group__in=group_ids)
        .select_related("bucket__bank_account", "created_by", "updated_by")
        .order_by("pk")
    )
    for leg in legs:
        legs_by_group[leg.transfer_group].append(leg)
    return legs_by_group


def account_history_rows(account):
    entries = list(
        LedgerEntry.objects.filter(bucket__bank_account=account)
        .select_related("bucket__bank_account", "created_by", "updated_by")
        .order_by("-date", "-created_at", "-pk")
    )
    group_ids = {entry.transfer_group for entry in entries if entry.transfer_group}
    legs_by_group = _fetch_transfer_legs_by_group(group_ids)

    rows = []
    seen_same_account_groups = set()
    for entry in entries:
        if entry.transfer_group is None:
            rows.append(
                {
                    "is_transfer": False,
                    "is_cross_account": False,
                    "entry": entry,
                    "transfer_group": None,
                    "date": entry.date,
                    "amount": entry.amount,
                    "transfer_amount": None,
                    "label": entry.label,
                    "note": entry.note,
                    "bucket": entry.bucket,
                    "source_bucket": None,
                    "destination_bucket": None,
                    "counterpart_bucket": None,
                    "counterpart_account": None,
                    "created_by": entry.created_by,
                    "updated_by": entry.updated_by,
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                }
            )
            continue

        group = entry.transfer_group
        legs = legs_by_group.get(group, [])
        counterpart = next((leg for leg in legs if leg.pk != entry.pk), None)
        if counterpart is None:
            # Malformed transfer group fallback (also flagged by audit_invariants).
            rows.append(
                {
                    "is_transfer": True,
                    "is_cross_account": False,
                    "entry": entry,
                    "transfer_group": group,
                    "date": entry.date,
                    "amount": entry.amount,
                    "transfer_amount": abs(entry.amount),
                    "label": "",
                    "note": entry.note,
                    "bucket": entry.bucket,
                    "source_bucket": entry.bucket if entry.amount < 0 else None,
                    "destination_bucket": entry.bucket if entry.amount > 0 else None,
                    "counterpart_bucket": None,
                    "counterpart_account": None,
                    "created_by": entry.created_by,
                    "updated_by": entry.updated_by,
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                }
            )
            continue

        source_leg = entry if entry.amount < 0 else counterpart
        dest_leg = counterpart if entry.amount < 0 else entry
        is_cross_account = counterpart.bucket.bank_account_id != account.pk

        if not is_cross_account:
            if group in seen_same_account_groups:
                continue
            seen_same_account_groups.add(group)
            rows.append(
                {
                    "is_transfer": True,
                    "is_cross_account": False,
                    "entry": entry,
                    "transfer_group": group,
                    "date": entry.date,
                    "amount": Decimal("0.00"),
                    "transfer_amount": abs(entry.amount),
                    "label": "",
                    "note": entry.note,
                    "bucket": entry.bucket,
                    "source_bucket": source_leg.bucket,
                    "destination_bucket": dest_leg.bucket,
                    "counterpart_bucket": counterpart.bucket,
                    "counterpart_account": counterpart.bucket.bank_account,
                    "created_by": entry.created_by,
                    "updated_by": entry.updated_by,
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                }
            )
        else:
            rows.append(
                {
                    "is_transfer": True,
                    "is_cross_account": True,
                    "entry": entry,
                    "transfer_group": group,
                    "date": entry.date,
                    "amount": entry.amount,
                    "transfer_amount": abs(entry.amount),
                    "label": "",
                    "note": entry.note,
                    "bucket": entry.bucket,
                    "source_bucket": source_leg.bucket,
                    "destination_bucket": dest_leg.bucket,
                    "counterpart_bucket": counterpart.bucket,
                    "counterpart_account": counterpart.bucket.bank_account,
                    "created_by": entry.created_by,
                    "updated_by": entry.updated_by,
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                }
            )
    return rows


def bucket_history_rows(bucket):
    entries = list(
        LedgerEntry.objects.filter(bucket=bucket)
        .select_related("bucket__bank_account", "created_by", "updated_by")
        .order_by("-date", "-created_at", "-pk")
    )
    group_ids = {entry.transfer_group for entry in entries if entry.transfer_group}
    legs_by_group = _fetch_transfer_legs_by_group(group_ids)

    rows = []
    for entry in entries:
        if entry.transfer_group is None:
            rows.append(
                {
                    "is_transfer": False,
                    "is_cross_account": False,
                    "entry": entry,
                    "transfer_group": None,
                    "date": entry.date,
                    "amount": entry.amount,
                    "transfer_amount": None,
                    "label": entry.label,
                    "note": entry.note,
                    "bucket": entry.bucket,
                    "source_bucket": None,
                    "destination_bucket": None,
                    "counterpart_bucket": None,
                    "counterpart_account": None,
                    "created_by": entry.created_by,
                    "updated_by": entry.updated_by,
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                }
            )
            continue

        legs = legs_by_group.get(entry.transfer_group, [])
        counterpart = next((leg for leg in legs if leg.pk != entry.pk), None)
        source_bucket = (
            entry.bucket
            if entry.amount < 0
            else (counterpart.bucket if counterpart is not None else None)
        )
        destination_bucket = (
            entry.bucket
            if entry.amount > 0
            else (counterpart.bucket if counterpart is not None else None)
        )
        is_cross_account = (
            counterpart is not None
            and counterpart.bucket.bank_account_id != bucket.bank_account_id
        )
        rows.append(
            {
                "is_transfer": True,
                "is_cross_account": is_cross_account,
                "entry": entry,
                "transfer_group": entry.transfer_group,
                "date": entry.date,
                "amount": entry.amount,
                "transfer_amount": abs(entry.amount),
                "label": "",
                "note": entry.note,
                "bucket": entry.bucket,
                "source_bucket": source_bucket,
                "destination_bucket": destination_bucket,
                "counterpart_bucket": counterpart.bucket if counterpart is not None else None,
                "counterpart_account": (
                    counterpart.bucket.bank_account if counterpart is not None else None
                ),
                "created_by": entry.created_by,
                "updated_by": entry.updated_by,
                "created_at": entry.created_at,
                "updated_at": entry.updated_at,
            }
        )
    return rows


def transfer_read_model(transfer_group):
    if not isinstance(transfer_group, UUID):
        try:
            transfer_group = UUID(str(transfer_group))
        except (TypeError, ValueError):
            raise ValidationError({"transfer_group": "A valid transfer group UUID is required."})
    legs = list(
        LedgerEntry.objects.select_related(
            "bucket__bank_account", "created_by", "updated_by"
        )
        .filter(transfer_group=transfer_group)
        .order_by("pk")
    )
    if len(legs) != 2:
        raise ValidationError({"transfer_group": "Transfer group must contain exactly two legs."})
    negatives = [leg for leg in legs if leg.amount < 0]
    positives = [leg for leg in legs if leg.amount > 0]
    if len(negatives) != 1 or len(positives) != 1:
        raise ValidationError(
            {"transfer_group": "Transfer group must have one outgoing and one incoming leg."}
        )
    source_entry = negatives[0]
    destination_entry = positives[0]
    return {
        "transfer_group": transfer_group,
        "source_entry": source_entry,
        "destination_entry": destination_entry,
        "source_bucket": source_entry.bucket,
        "destination_bucket": destination_entry.bucket,
        "amount": destination_entry.amount,
        "date": source_entry.date,
        "note": source_entry.note,
        "created_by": source_entry.created_by,
        "updated_by": source_entry.updated_by,
        "created_at": source_entry.created_at,
        "updated_at": source_entry.updated_at,
    }
