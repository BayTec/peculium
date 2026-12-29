from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db.models import Count, Q, Sum

from ledger import recurrence
from ledger.models import (
    ActualBankBalanceSnapshot,
    BankAccount,
    Bucket,
    LedgerEntry,
    RecurringOccurrence,
    RecurringRule,
    TransactionTemplate,
    utc_today,
)
from ledger.validations import validate_currency


def _decimal_total(value):
    return value if value is not None else Decimal("0.00")


def _bucket_referenced_by_templates_or_rules(bucket):
    return (
        TransactionTemplate.objects.filter(
            Q(bucket=bucket) | Q(source_bucket=bucket) | Q(destination_bucket=bucket)
        ).exists()
        or RecurringRule.objects.filter(
            Q(bucket=bucket) | Q(source_bucket=bucket) | Q(destination_bucket=bucket)
        ).exists()
    )


def _account_referenced_by_templates_or_rules(account):
    return (
        TransactionTemplate.objects.filter(
            Q(bucket__bank_account=account)
            | Q(source_bucket__bank_account=account)
            | Q(destination_bucket__bank_account=account)
        ).exists()
        or RecurringRule.objects.filter(
            Q(bucket__bank_account=account)
            | Q(source_bucket__bank_account=account)
            | Q(destination_bucket__bank_account=account)
        ).exists()
    )


def can_delete_account(account):
    return (
        not LedgerEntry.objects.filter(bucket__bank_account=account).exists()
        and not ActualBankBalanceSnapshot.objects.filter(bank_account=account).exists()
        and not _account_referenced_by_templates_or_rules(account)
    )


def can_delete_bucket(bucket):
    return (
        not LedgerEntry.objects.filter(bucket=bucket).exists()
        and not _bucket_referenced_by_templates_or_rules(bucket)
    )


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

    referenced_bucket_ids = set()
    for row in TransactionTemplate.objects.values_list(
        "bucket_id", "source_bucket_id", "destination_bucket_id"
    ):
        referenced_bucket_ids.update(pk for pk in row if pk is not None)
    for row in RecurringRule.objects.values_list(
        "bucket_id", "source_bucket_id", "destination_bucket_id"
    ):
        referenced_bucket_ids.update(pk for pk in row if pk is not None)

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
        account_has_referenced_bucket = False
        for bucket in buckets_by_account[account.pk]:
            if bucket.pk in referenced_bucket_ids:
                account_has_referenced_bucket = True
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
                "can_delete": (
                    bucket.pk not in buckets_with_entries
                    and bucket.pk not in referenced_bucket_ids
                ),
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
                and not account_has_referenced_bucket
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


# --- Templates & Recurring Rules ---

def _archived_target_warnings(obj):
    warnings = []
    if obj.kind == "external":
        if obj.bucket and (obj.bucket.archived or obj.bucket.bank_account.archived):
            warnings.append(
                f"Target bucket '{obj.bucket.bank_account.name} / {obj.bucket.name}' is archived."
            )
    else:
        if obj.source_bucket and (
            obj.source_bucket.archived or obj.source_bucket.bank_account.archived
        ):
            warnings.append(
                f"Source bucket '{obj.source_bucket.bank_account.name} / {obj.source_bucket.name}' is archived."
            )
        if obj.destination_bucket and (
            obj.destination_bucket.archived or obj.destination_bucket.bank_account.archived
        ):
            warnings.append(
                f"Destination bucket '{obj.destination_bucket.bank_account.name} / {obj.destination_bucket.name}' is archived."
            )
    return warnings


def list_templates():
    templates = list(
        TransactionTemplate.objects.select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
            "created_by",
            "updated_by",
        ).order_by("name", "pk")
    )
    return [
        {
            "template": tpl,
            "archived_warnings": _archived_target_warnings(tpl),
        }
        for tpl in templates
    ]


def _rule_due_dates(rule, *, as_of_date, handled_dates):
    if not rule.is_active or rule.next_run_date is None:
        return []
    return [
        d
        for d in recurrence.iter_due_dates(
            rule.next_run_date,
            as_of_date=as_of_date,
            frequency=rule.frequency,
            anchor_date=rule.start_date,
            end_date=rule.end_date,
            monthly_day_rule=rule.monthly_day_rule,
        )
        if d not in handled_dates
    ]


def due_manual_occurrences(*, as_of_date=None):
    cutoff = utc_today() if as_of_date is None else as_of_date
    rules = list(
        RecurringRule.objects.filter(
            is_active=True,
            posting_mode=RecurringRule.MODE_MANUAL,
            next_run_date__isnull=False,
            next_run_date__lte=cutoff,
        )
        .select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
        )
        .order_by("next_run_date", "name", "pk")
    )
    if not rules:
        return []

    rule_ids = [r.pk for r in rules]
    handled_by_rule = defaultdict(set)
    for rule_id, scheduled_date in RecurringOccurrence.objects.filter(
        rule_id__in=rule_ids
    ).values_list("rule_id", "scheduled_date"):
        handled_by_rule[rule_id].add(scheduled_date)

    items = []
    for rule in rules:
        for due_date in _rule_due_dates(
            rule,
            as_of_date=cutoff,
            handled_dates=handled_by_rule[rule.pk],
        ):
            items.append(
                {
                    "rule": rule,
                    "scheduled_date": due_date,
                    "is_overdue": due_date < cutoff,
                    "archived_warnings": _archived_target_warnings(rule),
                }
            )
    items.sort(key=lambda item: (item["scheduled_date"], item["rule"].name.lower(), item["rule"].pk))
    return items


def due_manual_count(*, as_of_date=None):
    return len(due_manual_occurrences(as_of_date=as_of_date))


def list_recurring_rules(*, as_of_date=None):
    cutoff = utc_today() if as_of_date is None else as_of_date
    rules = list(
        RecurringRule.objects.select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
            "created_by",
            "updated_by",
        ).order_by("name", "pk")
    )
    handled_by_rule = defaultdict(set)
    counts_by_rule = defaultdict(int)
    for rule_id, scheduled_date in RecurringOccurrence.objects.values_list(
        "rule_id", "scheduled_date"
    ):
        handled_by_rule[rule_id].add(scheduled_date)
        counts_by_rule[rule_id] += 1

    active_rules = []
    inactive_rules = []
    for rule in rules:
        due_dates = _rule_due_dates(
            rule,
            as_of_date=cutoff,
            handled_dates=handled_by_rule[rule.pk],
        )
        is_completed = rule.next_run_date is None and rule.end_date is not None
        item = {
            "rule": rule,
            "due_count": len(due_dates),
            "next_due_date": due_dates[0] if due_dates else None,
            "is_completed": is_completed,
            "occurrence_count": counts_by_rule[rule.pk],
            "archived_warnings": _archived_target_warnings(rule),
        }
        if rule.is_active and not is_completed:
            active_rules.append(item)
        else:
            inactive_rules.append(item)

    return {
        "active_rules": active_rules,
        "inactive_rules": inactive_rules,
    }


def recurring_rule_detail(rule, *, as_of_date=None):
    cutoff = utc_today() if as_of_date is None else as_of_date
    occurrences = list(
        RecurringOccurrence.objects.filter(rule=rule)
        .select_related("ledger_entry__bucket", "executed_by")
        .order_by("-scheduled_date", "-executed_at", "-pk")
    )
    handled_dates = {occ.scheduled_date for occ in occurrences}
    transfer_groups = {
        occ.transfer_group for occ in occurrences if occ.transfer_group is not None
    }
    existing_transfer_groups = set()
    if transfer_groups:
        existing_transfer_groups = set(
            LedgerEntry.objects.filter(transfer_group__in=transfer_groups)
            .values_list("transfer_group", flat=True)
            .distinct()
        )

    history = []
    for occ in occurrences:
        if occ.status == RecurringOccurrence.STATUS_POSTED:
            if rule.kind == RecurringRule.KIND_EXTERNAL:
                link_exists = occ.ledger_entry_id is not None
            else:
                link_exists = (
                    occ.transfer_group is not None
                    and occ.transfer_group in existing_transfer_groups
                )
        else:
            link_exists = False
        history.append(
            {
                "occurrence": occ,
                "link_exists": link_exists,
            }
        )

    due_dates = _rule_due_dates(
        rule,
        as_of_date=cutoff,
        handled_dates=handled_dates,
    )
    return {
        "rule": rule,
        "due_dates": due_dates,
        "archived_warnings": _archived_target_warnings(rule),
        "history": history,
        "is_completed": rule.next_run_date is None and rule.end_date is not None,
    }


def archive_read_model(*, currency="EUR"):
    currency = validate_currency(currency)

    accounts = list(
        BankAccount.objects.filter(currency=currency, archived=True).order_by("name", "pk")
    )
    archived_bucket_objs = list(
        Bucket.objects.filter(bank_account__currency=currency, archived=True)
        .select_related("bank_account")
        .order_by("bank_account__name", "name", "pk")
    )

    referenced_bucket_ids = set()
    for row in TransactionTemplate.objects.values_list(
        "bucket_id", "source_bucket_id", "destination_bucket_id"
    ):
        referenced_bucket_ids.update(pk for pk in row if pk is not None)
    for row in RecurringRule.objects.values_list(
        "bucket_id", "source_bucket_id", "destination_bucket_id"
    ):
        referenced_bucket_ids.update(pk for pk in row if pk is not None)

    account_ids = [a.pk for a in accounts]
    account_totals = {}
    account_entry_counts = {}
    account_bucket_counts = {}
    account_referenced_ids = set()
    latest_snapshot_by_account = {}
    accounts_with_snapshots = set()

    if account_ids:
        for row in (
            LedgerEntry.objects.filter(
                bucket__bank_account_id__in=account_ids,
                bucket__bank_account__currency=currency,
            )
            .values("bucket__bank_account_id")
            .annotate(total=Sum("amount"), count=Count("id"))
        ):
            aid = row["bucket__bank_account_id"]
            account_totals[aid] = _decimal_total(row["total"])
            account_entry_counts[aid] = row["count"]

        for row in (
            Bucket.objects.filter(bank_account_id__in=account_ids)
            .values("bank_account_id")
            .annotate(count=Count("id"))
        ):
            account_bucket_counts[row["bank_account_id"]] = row["count"]

        if referenced_bucket_ids:
            account_referenced_ids = set(
                Bucket.objects.filter(
                    bank_account_id__in=account_ids,
                    pk__in=referenced_bucket_ids,
                ).values_list("bank_account_id", flat=True)
            )

        for snap in (
            ActualBankBalanceSnapshot.objects.filter(
                bank_account_id__in=account_ids,
                bank_account__currency=currency,
            )
            .select_related("created_by")
            .order_by("-taken_at", "-pk")
        ):
            latest_snapshot_by_account.setdefault(snap.bank_account_id, snap)
        accounts_with_snapshots = set(latest_snapshot_by_account.keys())

    archived_accounts = []
    for account in accounts:
        calculated = account_totals.get(account.pk, Decimal("0.00"))
        entry_count = account_entry_counts.get(account.pk, 0)
        latest_snapshot = latest_snapshot_by_account.get(account.pk)
        actual_balance = (
            latest_snapshot.actual_balance if latest_snapshot is not None else None
        )
        gap = actual_balance - calculated if actual_balance is not None else None
        warnings = []
        if calculated < 0:
            warnings.append("Overdraft: account calculated balance is negative.")
        archived_accounts.append(
            {
                "account": account,
                "id": account.pk,
                "name": account.name,
                "calculated_balance": calculated,
                "latest_snapshot": latest_snapshot,
                "actual_balance": actual_balance,
                "gap": gap,
                "bucket_count": account_bucket_counts.get(account.pk, 0),
                "entry_count": entry_count,
                "warnings": warnings,
                "can_delete": (
                    entry_count == 0
                    and account.pk not in accounts_with_snapshots
                    and account.pk not in account_referenced_ids
                ),
            }
        )

    bucket_ids = [b.pk for b in archived_bucket_objs]
    bucket_totals = {}
    bucket_entry_counts = {}
    if bucket_ids:
        for row in (
            LedgerEntry.objects.filter(
                bucket_id__in=bucket_ids,
                bucket__bank_account__currency=currency,
            )
            .values("bucket_id")
            .annotate(total=Sum("amount"), count=Count("id"))
        ):
            bid = row["bucket_id"]
            bucket_totals[bid] = _decimal_total(row["total"])
            bucket_entry_counts[bid] = row["count"]

    archived_buckets = []
    for bucket in archived_bucket_objs:
        balance = bucket_totals.get(bucket.pk, Decimal("0.00"))
        entry_count = bucket_entry_counts.get(bucket.pk, 0)
        warnings = []
        if balance < 0:
            warnings.append("Overspending: bucket balance is negative.")
        archived_buckets.append(
            {
                "bucket": bucket,
                "id": bucket.pk,
                "name": bucket.name,
                "account": bucket.bank_account,
                "account_archived": bucket.bank_account.archived,
                "balance": balance,
                "entry_count": entry_count,
                "warnings": warnings,
                "can_delete": (
                    entry_count == 0 and bucket.pk not in referenced_bucket_ids
                ),
            }
        )

    return {
        "currency": currency,
        "archived_accounts": archived_accounts,
        "archived_buckets": archived_buckets,
        "total_archived_count": len(archived_accounts) + len(archived_buckets),
    }


def recent_external_labels(*, limit=12, currency="EUR"):
    """Return distinct recent external transaction labels, newest first."""
    currency = validate_currency(currency)
    if limit <= 0:
        return []
    labels = []
    seen = set()
    queryset = (
        LedgerEntry.objects.filter(
            transfer_group__isnull=True,
            bucket__bank_account__currency=currency,
        )
        .exclude(label="")
        .order_by("-date", "-created_at", "-pk")
        .values_list("label", flat=True)[: max(limit * 10, 100)]
    )
    for raw in queryset:
        cleaned = raw.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        labels.append(cleaned)
        if len(labels) >= limit:
            break
    return labels
