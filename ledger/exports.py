import csv
import io
import json
import zipfile
from collections import defaultdict
from datetime import datetime, timezone as datetime_timezone
from decimal import Decimal
from importlib import metadata as importlib_metadata

from django.db.models import Sum

from ledger import selectors
from ledger.models import (
    ActualBankBalanceSnapshot,
    BankAccount,
    Bucket,
    LedgerEntry,
    RecurringOccurrence,
    RecurringRule,
    TransactionTemplate,
)
from ledger.timezones import get_display_timezone

SCHEMA_VERSION = 1
DEFAULT_CURRENCY = "EUR"


def _format_decimal(value):
    if value is None:
        return None
    return f"{Decimal(value):.2f}"


def _format_decimal_csv(value):
    formatted = _format_decimal(value)
    return "" if formatted is None else formatted


def _format_utc(dt):
    if dt is None:
        return None
    return dt.astimezone(datetime_timezone.utc).isoformat().replace("+00:00", "Z")


def _format_date(value):
    if value is None:
        return None
    return value.isoformat()


def _username(user):
    return user.username if user is not None else None


def _app_version():
    try:
        return importlib_metadata.version("peculium")
    except importlib_metadata.PackageNotFoundError:
        return "1.0.0"


def _account_balances_and_snapshots():
    account_totals = defaultdict(lambda: Decimal("0.00"))
    bucket_totals = defaultdict(lambda: Decimal("0.00"))
    rows = (
        LedgerEntry.objects.values("bucket_id", "bucket__bank_account_id")
        .annotate(total=Sum("amount"))
    )
    for row in rows:
        total = row["total"] if row["total"] is not None else Decimal("0.00")
        bucket_totals[row["bucket_id"]] += total
        account_totals[row["bucket__bank_account_id"]] += total

    latest_snapshots = {}
    for snapshot in ActualBankBalanceSnapshot.objects.order_by("taken_at", "pk"):
        latest_snapshots[snapshot.bank_account_id] = snapshot

    return account_totals, bucket_totals, latest_snapshots


def _transfer_counterparties(entries):
    groups = defaultdict(list)
    for entry in entries:
        if entry.transfer_group is not None:
            groups[entry.transfer_group].append(entry)

    counterparties = {}
    for group_entries in groups.values():
        if len(group_entries) != 2:
            continue
        first, second = group_entries
        counterparties[first.pk] = second
        counterparties[second.pk] = first
    return counterparties


def export_ledger_json_payload(*, app_version=None):
    now_utc = datetime.now(datetime_timezone.utc)
    resolved_version = app_version if app_version is not None else _app_version()
    account_totals, bucket_totals, latest_snapshots = _account_balances_and_snapshots()

    accounts = list(BankAccount.objects.order_by("pk"))
    buckets = list(Bucket.objects.select_related("bank_account").order_by("pk"))
    entries = list(
        LedgerEntry.objects.select_related(
            "bucket__bank_account",
            "created_by",
            "updated_by",
        ).order_by("date", "pk")
    )
    snapshots = list(
        ActualBankBalanceSnapshot.objects.select_related(
            "bank_account",
            "created_by",
        ).order_by("taken_at", "pk")
    )
    templates = list(
        TransactionTemplate.objects.select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
            "created_by",
            "updated_by",
        ).order_by("pk")
    )
    rules = list(
        RecurringRule.objects.select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
            "created_by",
            "updated_by",
        ).order_by("pk")
    )
    occurrences = list(
        RecurringOccurrence.objects.select_related(
            "rule",
            "executed_by",
        ).order_by("scheduled_date", "pk")
    )

    account_payloads = []
    for account in accounts:
        calc_balance = account_totals[account.pk]
        latest = latest_snapshots.get(account.pk)
        actual_balance = latest.actual_balance if latest is not None else None
        gap = (actual_balance - calc_balance) if actual_balance is not None else None
        account_payloads.append(
            {
                "id": account.pk,
                "name": account.name,
                "currency": account.currency,
                "archived": account.archived,
                "created_at_utc": _format_utc(account.created_at),
                "calculated_balance_eur": _format_decimal(calc_balance),
                "latest_actual_balance_eur": _format_decimal(actual_balance),
                "gap_eur": _format_decimal(gap),
            }
        )

    bucket_payloads = [
        {
            "id": bucket.pk,
            "bank_account_id": bucket.bank_account_id,
            "bank_account_name": bucket.bank_account.name,
            "name": bucket.name,
            "archived": bucket.archived,
            "created_at_utc": _format_utc(bucket.created_at),
            "balance_eur": _format_decimal(bucket_totals[bucket.pk]),
        }
        for bucket in buckets
    ]

    entry_payloads = [
        {
            "id": entry.pk,
            "kind": "transfer" if entry.transfer_group is not None else "external",
            "transfer_group": str(entry.transfer_group) if entry.transfer_group else None,
            "date": _format_date(entry.date),
            "amount_eur": _format_decimal(entry.amount),
            "currency": entry.bucket.bank_account.currency,
            "bank_account_id": entry.bucket.bank_account_id,
            "bank_account_name": entry.bucket.bank_account.name,
            "bucket_id": entry.bucket_id,
            "bucket_name": entry.bucket.name,
            "label": entry.label,
            "note": entry.note,
            "created_by": _username(entry.created_by),
            "updated_by": _username(entry.updated_by),
            "created_at_utc": _format_utc(entry.created_at),
            "updated_at_utc": _format_utc(entry.updated_at),
        }
        for entry in entries
    ]

    snapshot_payloads = [
        {
            "id": snap.pk,
            "bank_account_id": snap.bank_account_id,
            "bank_account_name": snap.bank_account.name,
            "actual_balance_eur": _format_decimal(snap.actual_balance),
            "currency": snap.currency,
            "taken_at_utc": _format_utc(snap.taken_at),
            "note": snap.note,
            "created_by": _username(snap.created_by),
            "created_at_utc": _format_utc(snap.created_at),
        }
        for snap in snapshots
    ]

    template_payloads = [
        {
            "id": tpl.pk,
            "name": tpl.name,
            "kind": tpl.kind,
            "direction": tpl.direction,
            "amount_eur": _format_decimal(tpl.amount),
            "bucket_id": tpl.bucket_id,
            "bucket_name": tpl.bucket.name if tpl.bucket is not None else None,
            "source_bucket_id": tpl.source_bucket_id,
            "source_bucket_name": (
                tpl.source_bucket.name if tpl.source_bucket is not None else None
            ),
            "destination_bucket_id": tpl.destination_bucket_id,
            "destination_bucket_name": (
                tpl.destination_bucket.name
                if tpl.destination_bucket is not None
                else None
            ),
            "label": tpl.label,
            "note": tpl.note,
            "created_by": _username(tpl.created_by),
            "updated_by": _username(tpl.updated_by),
            "created_at_utc": _format_utc(tpl.created_at),
            "updated_at_utc": _format_utc(tpl.updated_at),
        }
        for tpl in templates
    ]

    rule_payloads = [
        {
            "id": rule.pk,
            "name": rule.name,
            "kind": rule.kind,
            "amount_eur": _format_decimal(rule.amount),
            "bucket_id": rule.bucket_id,
            "bucket_name": rule.bucket.name if rule.bucket is not None else None,
            "source_bucket_id": rule.source_bucket_id,
            "source_bucket_name": (
                rule.source_bucket.name if rule.source_bucket is not None else None
            ),
            "destination_bucket_id": rule.destination_bucket_id,
            "destination_bucket_name": (
                rule.destination_bucket.name
                if rule.destination_bucket is not None
                else None
            ),
            "label": rule.label,
            "note": rule.note,
            "frequency": rule.frequency,
            "monthly_day_rule": rule.monthly_day_rule,
            "start_date": _format_date(rule.start_date),
            "end_date": _format_date(rule.end_date),
            "next_run_date": _format_date(rule.next_run_date),
            "posting_mode": rule.posting_mode,
            "is_active": rule.is_active,
            "created_by": _username(rule.created_by),
            "updated_by": _username(rule.updated_by),
            "created_at_utc": _format_utc(rule.created_at),
            "updated_at_utc": _format_utc(rule.updated_at),
        }
        for rule in rules
    ]

    occurrence_payloads = [
        {
            "id": occ.pk,
            "rule_id": occ.rule_id,
            "rule_name": occ.rule.name,
            "scheduled_date": _format_date(occ.scheduled_date),
            "status": occ.status,
            "trigger": occ.trigger,
            "ledger_entry_id": occ.ledger_entry_id,
            "transfer_group": str(occ.transfer_group) if occ.transfer_group else None,
            "executed_at_utc": _format_utc(occ.executed_at),
            "executed_by": _username(occ.executed_by),
        }
        for occ in occurrences
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "app_version": resolved_version,
        "exported_at_utc": _format_utc(now_utc),
        "currency": DEFAULT_CURRENCY,
        "display_timezone": get_display_timezone(),
        "summary": {
            "system_total_eur": _format_decimal(
                selectors.system_total(currency=DEFAULT_CURRENCY)
            ),
            "counts": {
                "bank_accounts": len(account_payloads),
                "buckets": len(bucket_payloads),
                "entries": len(entry_payloads),
                "snapshots": len(snapshot_payloads),
                "templates": len(template_payloads),
                "recurring_rules": len(rule_payloads),
                "recurring_occurrences": len(occurrence_payloads),
            },
        },
        "bank_accounts": account_payloads,
        "buckets": bucket_payloads,
        "entries": entry_payloads,
        "snapshots": snapshot_payloads,
        "templates": template_payloads,
        "recurring_rules": rule_payloads,
        "recurring_occurrences": occurrence_payloads,
    }


def export_ledger_json_bytes(*, app_version=None):
    payload = export_ledger_json_payload(app_version=app_version)
    return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")


def _write_csv(headers, rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


def export_accounts_csv():
    account_totals, _, latest_snapshots = _account_balances_and_snapshots()
    accounts = BankAccount.objects.order_by("pk")
    rows = []
    for account in accounts:
        calc_balance = account_totals[account.pk]
        latest = latest_snapshots.get(account.pk)
        actual_balance = latest.actual_balance if latest is not None else None
        gap = (actual_balance - calc_balance) if actual_balance is not None else None
        rows.append(
            [
                account.pk,
                account.name,
                account.currency,
                "true" if account.archived else "false",
                _format_decimal_csv(calc_balance),
                _format_decimal_csv(actual_balance),
                _format_decimal_csv(gap),
                _format_utc(account.created_at),
            ]
        )
    return _write_csv(
        [
            "id",
            "name",
            "currency",
            "archived",
            "calculated_balance_eur",
            "latest_actual_balance_eur",
            "gap_eur",
            "created_at_utc",
        ],
        rows,
    )


def export_buckets_csv():
    _, bucket_totals, _ = _account_balances_and_snapshots()
    buckets = Bucket.objects.select_related("bank_account").order_by("pk")
    rows = [
        [
            bucket.pk,
            bucket.bank_account_id,
            bucket.bank_account.name,
            bucket.name,
            "true" if bucket.archived else "false",
            _format_decimal_csv(bucket_totals[bucket.pk]),
            _format_utc(bucket.created_at),
        ]
        for bucket in buckets
    ]
    return _write_csv(
        [
            "id",
            "bank_account_id",
            "bank_account",
            "name",
            "archived",
            "balance_eur",
            "created_at_utc",
        ],
        rows,
    )


def export_entries_csv():
    entries = list(
        LedgerEntry.objects.select_related(
            "bucket__bank_account",
            "created_by",
            "updated_by",
        ).order_by("date", "pk")
    )
    counterparties = _transfer_counterparties(entries)
    rows = []
    for entry in entries:
        other = counterparties.get(entry.pk)
        rows.append(
            [
                entry.pk,
                "transfer" if entry.transfer_group is not None else "external",
                str(entry.transfer_group) if entry.transfer_group else "",
                _format_date(entry.date),
                _format_decimal_csv(entry.amount),
                entry.bucket.bank_account.currency,
                entry.bucket.bank_account_id,
                entry.bucket.bank_account.name,
                entry.bucket_id,
                entry.bucket.name,
                other.bucket.bank_account.name if other is not None else "",
                other.bucket.name if other is not None else "",
                entry.label,
                entry.note,
                _username(entry.created_by) or "",
                _username(entry.updated_by) or "",
                _format_utc(entry.created_at),
                _format_utc(entry.updated_at),
            ]
        )
    return _write_csv(
        [
            "id",
            "kind",
            "transfer_group",
            "date",
            "amount_eur",
            "currency",
            "bank_account_id",
            "bank_account",
            "bucket_id",
            "bucket",
            "counterparty_account",
            "counterparty_bucket",
            "label",
            "note",
            "created_by",
            "updated_by",
            "created_at_utc",
            "updated_at_utc",
        ],
        rows,
    )


def export_snapshots_csv():
    snapshots = ActualBankBalanceSnapshot.objects.select_related(
        "bank_account",
        "created_by",
    ).order_by("taken_at", "pk")
    rows = [
        [
            snap.pk,
            snap.bank_account_id,
            snap.bank_account.name,
            _format_decimal_csv(snap.actual_balance),
            snap.currency,
            _format_utc(snap.taken_at),
            snap.note,
            _username(snap.created_by) or "",
            _format_utc(snap.created_at),
        ]
        for snap in snapshots
    ]
    return _write_csv(
        [
            "id",
            "bank_account_id",
            "bank_account",
            "actual_balance_eur",
            "currency",
            "taken_at_utc",
            "note",
            "created_by",
            "created_at_utc",
        ],
        rows,
    )


def export_templates_csv():
    templates = TransactionTemplate.objects.select_related(
        "bucket__bank_account",
        "source_bucket__bank_account",
        "destination_bucket__bank_account",
        "created_by",
        "updated_by",
    ).order_by("pk")
    rows = [
        [
            tpl.pk,
            tpl.name,
            tpl.kind,
            tpl.direction,
            _format_decimal_csv(tpl.amount),
            tpl.bucket_id if tpl.bucket_id is not None else "",
            tpl.bucket.name if tpl.bucket is not None else "",
            tpl.source_bucket_id if tpl.source_bucket_id is not None else "",
            tpl.source_bucket.name if tpl.source_bucket is not None else "",
            tpl.destination_bucket_id if tpl.destination_bucket_id is not None else "",
            tpl.destination_bucket.name if tpl.destination_bucket is not None else "",
            tpl.label,
            tpl.note,
            _username(tpl.created_by) or "",
            _username(tpl.updated_by) or "",
            _format_utc(tpl.created_at),
            _format_utc(tpl.updated_at),
        ]
        for tpl in templates
    ]
    return _write_csv(
        [
            "id",
            "name",
            "kind",
            "direction",
            "amount_eur",
            "bucket_id",
            "bucket",
            "source_bucket_id",
            "source_bucket",
            "destination_bucket_id",
            "destination_bucket",
            "label",
            "note",
            "created_by",
            "updated_by",
            "created_at_utc",
            "updated_at_utc",
        ],
        rows,
    )


def export_recurring_rules_csv():
    rules = RecurringRule.objects.select_related(
        "bucket__bank_account",
        "source_bucket__bank_account",
        "destination_bucket__bank_account",
        "created_by",
        "updated_by",
    ).order_by("pk")
    rows = [
        [
            rule.pk,
            rule.name,
            rule.kind,
            _format_decimal_csv(rule.amount),
            rule.bucket_id if rule.bucket_id is not None else "",
            rule.bucket.name if rule.bucket is not None else "",
            rule.source_bucket_id if rule.source_bucket_id is not None else "",
            rule.source_bucket.name if rule.source_bucket is not None else "",
            rule.destination_bucket_id if rule.destination_bucket_id is not None else "",
            rule.destination_bucket.name if rule.destination_bucket is not None else "",
            rule.label,
            rule.note,
            rule.frequency,
            rule.monthly_day_rule,
            _format_date(rule.start_date) or "",
            _format_date(rule.end_date) or "",
            _format_date(rule.next_run_date) or "",
            rule.posting_mode,
            "true" if rule.is_active else "false",
            _username(rule.created_by) or "",
            _username(rule.updated_by) or "",
            _format_utc(rule.created_at),
            _format_utc(rule.updated_at),
        ]
        for rule in rules
    ]
    return _write_csv(
        [
            "id",
            "name",
            "kind",
            "amount_eur",
            "bucket_id",
            "bucket",
            "source_bucket_id",
            "source_bucket",
            "destination_bucket_id",
            "destination_bucket",
            "label",
            "note",
            "frequency",
            "monthly_day_rule",
            "start_date",
            "end_date",
            "next_run_date",
            "posting_mode",
            "is_active",
            "created_by",
            "updated_by",
            "created_at_utc",
            "updated_at_utc",
        ],
        rows,
    )


def export_recurring_occurrences_csv():
    occurrences = RecurringOccurrence.objects.select_related(
        "rule",
        "executed_by",
    ).order_by("scheduled_date", "pk")
    rows = [
        [
            occ.pk,
            occ.rule_id,
            occ.rule.name,
            _format_date(occ.scheduled_date) or "",
            occ.status,
            occ.trigger,
            occ.ledger_entry_id if occ.ledger_entry_id is not None else "",
            str(occ.transfer_group) if occ.transfer_group else "",
            _format_utc(occ.executed_at),
            _username(occ.executed_by) or "",
        ]
        for occ in occurrences
    ]
    return _write_csv(
        [
            "id",
            "rule_id",
            "rule",
            "scheduled_date",
            "status",
            "trigger",
            "ledger_entry_id",
            "transfer_group",
            "executed_at_utc",
            "executed_by",
        ],
        rows,
    )


def export_csv_bundle_zip():
    buffer = io.BytesIO()
    datasets = (
        ("accounts.csv", export_accounts_csv),
        ("buckets.csv", export_buckets_csv),
        ("entries.csv", export_entries_csv),
        ("snapshots.csv", export_snapshots_csv),
        ("templates.csv", export_templates_csv),
        ("recurring_rules.csv", export_recurring_rules_csv),
        ("recurring_occurrences.csv", export_recurring_occurrences_csv),
    )
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for filename, builder in datasets:
            archive.writestr(filename, builder().encode("utf-8"))
    return buffer.getvalue()
