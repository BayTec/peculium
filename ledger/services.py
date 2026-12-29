from datetime import date as date_type, datetime, timezone as datetime_timezone
from decimal import Decimal
from uuid import UUID, uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from ledger import recurrence, selectors, timezones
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
from ledger.validations import (
    validate_amount,
    validate_currency,
    validate_date,
    validate_direction,
    validate_frequency,
    validate_kind,
    validate_label,
    validate_monthly_day_rule,
    validate_name,
    validate_note,
    validate_posting_mode,
    validate_utc_datetime,
)


UNSET = object()


def _require_saved_account(account, *, field="account"):
    if (
        not isinstance(account, BankAccount)
        or account.pk is None
        or account._state.adding
        or not BankAccount.objects.filter(pk=account.pk).exists()
    ):
        raise ValidationError({field: "Bank account must be saved."})
    return account


def _require_saved_bucket(bucket, *, field="bucket"):
    if (
        not isinstance(bucket, Bucket)
        or bucket.pk is None
        or bucket._state.adding
        or not Bucket.objects.filter(pk=bucket.pk).exists()
    ):
        raise ValidationError({field: "Bucket must be saved."})
    validate_currency(bucket.bank_account.currency)
    return bucket


def _require_saved_entry(entry, *, field="entry"):
    if (
        not isinstance(entry, LedgerEntry)
        or entry.pk is None
        or entry._state.adding
        or not LedgerEntry.objects.filter(pk=entry.pk).exists()
    ):
        raise ValidationError({field: "Ledger entry must be saved."})
    return entry


def _require_saved_snapshot(snapshot, *, field="snapshot"):
    if (
        not isinstance(snapshot, ActualBankBalanceSnapshot)
        or snapshot.pk is None
        or snapshot._state.adding
        or not ActualBankBalanceSnapshot.objects.filter(pk=snapshot.pk).exists()
    ):
        raise ValidationError({field: "Snapshot must be saved."})
    return snapshot


def _load_transfer_legs(transfer_group):
    if not isinstance(transfer_group, UUID):
        try:
            transfer_group = UUID(str(transfer_group))
        except (TypeError, ValueError):
            raise ValidationError({"transfer_group": "A valid transfer group UUID is required."})
    legs = list(
        LedgerEntry.objects.select_related("bucket__bank_account")
        .filter(transfer_group=transfer_group)
        .order_by("pk")
    )
    if len(legs) != 2:
        raise ValidationError({"transfer_group": "Transfer group must contain exactly two legs."})
    negatives = [leg for leg in legs if leg.amount < 0]
    positives = [leg for leg in legs if leg.amount > 0]
    if len(negatives) != 1 or len(positives) != 1:
        raise ValidationError({"transfer_group": "Transfer group must have one outgoing and one incoming leg."})
    return negatives[0], positives[0]


# --- Accounts ---

def create_account(*, name, currency="EUR"):
    name = validate_name(name)
    currency = validate_currency(currency)
    return BankAccount.objects.create(name=name, currency=currency)


def get_account(account):
    if isinstance(account, BankAccount):
        return account
    return BankAccount.objects.get(pk=account)


def rename_account(account, name):
    account = _require_saved_account(account)
    name = validate_name(name)
    account.name = name
    account.save(update_fields=["name"])
    return account


def archive_account(account):
    account = _require_saved_account(account)
    account.archived = True
    account.save(update_fields=["archived"])
    return account


def unarchive_account(account):
    account = _require_saved_account(account)
    account.archived = False
    account.save(update_fields=["archived"])
    return account


@transaction.atomic
def delete_account(account):
    account = _require_saved_account(account)
    if LedgerEntry.objects.filter(bucket__bank_account=account).exists():
        raise ValidationError(
            {"account": "Accounts with transaction history cannot be deleted; archive them instead."}
        )
    if account.bank_balance_snapshots.exists():
        raise ValidationError(
            {"account": "Accounts with balance snapshots cannot be deleted; archive them instead."}
        )
    if selectors._account_referenced_by_templates_or_rules(account):
        raise ValidationError(
            {
                "account": (
                    "Accounts referenced by templates or recurring rules cannot be deleted; "
                    "remove or update those items first, or archive the account instead."
                )
            }
        )
    account.buckets.all().delete()
    account.delete()


# --- Buckets ---

def create_bucket(*, bank_account, name):
    name = validate_name(name)
    bank_account = _require_saved_account(bank_account, field="bank_account")
    validate_currency(bank_account.currency)
    return Bucket.objects.create(bank_account=bank_account, name=name)


def get_bucket(bucket):
    if isinstance(bucket, Bucket):
        return bucket
    return Bucket.objects.get(pk=bucket)


def rename_bucket(bucket, name):
    bucket = _require_saved_bucket(bucket)
    name = validate_name(name)
    bucket.name = name
    bucket.save(update_fields=["name"])
    return bucket


def archive_bucket(bucket):
    bucket = _require_saved_bucket(bucket)
    bucket.archived = True
    bucket.save(update_fields=["archived"])
    return bucket


def unarchive_bucket(bucket):
    bucket = _require_saved_bucket(bucket)
    bucket.archived = False
    bucket.save(update_fields=["archived"])
    return bucket


@transaction.atomic
def delete_bucket(bucket):
    bucket = _require_saved_bucket(bucket)
    if bucket.entries.exists():
        raise ValidationError(
            {"bucket": "Buckets with transaction history cannot be deleted; archive them instead."}
        )
    if selectors._bucket_referenced_by_templates_or_rules(bucket):
        raise ValidationError(
            {
                "bucket": (
                    "Buckets referenced by templates or recurring rules cannot be deleted; "
                    "remove or update those items first, or archive the bucket instead."
                )
            }
        )
    bucket.delete()


# --- External entries ---

@transaction.atomic
def record_external_entry(*, bucket, amount, label, date=None, note="", actor=None):
    bucket = _require_saved_bucket(bucket)
    amount = validate_amount(amount)
    label = validate_label(label)
    entry_date = validate_date(date)
    note = validate_note(note)
    return LedgerEntry.objects.create(
        bucket=bucket,
        amount=amount,
        date=entry_date,
        label=label,
        note=note,
        created_by=actor,
    )


@transaction.atomic
def update_external_entry(
    entry,
    *,
    bucket=UNSET,
    amount=UNSET,
    label=UNSET,
    date=UNSET,
    note=UNSET,
    actor=None,
):
    entry = _require_saved_entry(entry)
    if entry.transfer_group is not None:
        raise ValidationError(
            {"entry": "Transfer legs must be updated through update_transfer()."}
        )
    target_bucket = entry.bucket if bucket is UNSET else bucket
    target_bucket = _require_saved_bucket(target_bucket)
    target_amount = validate_amount(entry.amount if amount is UNSET else amount)
    target_label = validate_label(entry.label if label is UNSET else label)
    target_date = validate_date(entry.date if date is UNSET else date)
    target_note = validate_note(entry.note if note is UNSET else note)

    entry.bucket = target_bucket
    entry.amount = target_amount
    entry.label = target_label
    entry.date = target_date
    entry.note = target_note
    entry.updated_by = actor
    entry.save(
        update_fields=["bucket", "amount", "label", "date", "note", "updated_by", "updated_at"]
    )
    return entry


@transaction.atomic
def delete_external_entry(entry):
    entry = _require_saved_entry(entry)
    if entry.transfer_group is not None:
        raise ValidationError(
            {"entry": "Transfer legs must be deleted through delete_transfer()."}
        )
    entry.delete()


# --- Internal transfers ---

def _validate_transfer_buckets(source, destination):
    source = _require_saved_bucket(source, field="source")
    destination = _require_saved_bucket(destination, field="destination")
    if source.pk == destination.pk:
        raise ValidationError({"destination": "Source and destination buckets must differ."})
    source_currency = validate_currency(source.bank_account.currency)
    destination_currency = validate_currency(destination.bank_account.currency)
    if source_currency != destination_currency:
        raise ValidationError({"currency": "Transfers must use a single currency."})
    return source, destination


def _validate_transfer_amount(amount):
    amount = validate_amount(amount)
    if amount <= 0:
        raise ValidationError({"amount": "Transfer amount must be positive."})
    return amount


@transaction.atomic
def transfer_between_buckets(
    *,
    source,
    destination,
    amount,
    date=None,
    note="",
    actor=None,
):
    amount = _validate_transfer_amount(amount)
    if not isinstance(source, Bucket):
        raise ValidationError({"source": "A source bucket is required."})
    if not isinstance(destination, Bucket):
        raise ValidationError({"destination": "A destination bucket is required."})
    source_raw_currency = getattr(source.bank_account, "currency", None)
    destination_raw_currency = getattr(destination.bank_account, "currency", None)
    if (
        isinstance(source_raw_currency, str)
        and isinstance(destination_raw_currency, str)
        and source_raw_currency.strip().upper()
        != destination_raw_currency.strip().upper()
    ):
        raise ValidationError({"currency": "Transfers must use a single currency."})
    source, destination = _validate_transfer_buckets(source, destination)
    entry_date = validate_date(date)
    note = validate_note(note)
    transfer_group = uuid4()

    source_entry = LedgerEntry.objects.create(
        bucket=source,
        amount=-amount,
        date=entry_date,
        label="",
        note=note,
        transfer_group=transfer_group,
        created_by=actor,
    )
    destination_entry = LedgerEntry.objects.create(
        bucket=destination,
        amount=amount,
        date=entry_date,
        label="",
        note=note,
        transfer_group=transfer_group,
        created_by=actor,
    )
    return source_entry, destination_entry


@transaction.atomic
def update_transfer(
    transfer_group,
    *,
    source=UNSET,
    destination=UNSET,
    amount=UNSET,
    date=UNSET,
    note=UNSET,
    actor=None,
):
    source_entry, destination_entry = _load_transfer_legs(transfer_group)
    target_source = source_entry.bucket if source is UNSET else source
    target_destination = destination_entry.bucket if destination is UNSET else destination
    target_source, target_destination = _validate_transfer_buckets(
        target_source, target_destination
    )
    target_amount = _validate_transfer_amount(
        destination_entry.amount if amount is UNSET else amount
    )
    target_date = validate_date(source_entry.date if date is UNSET else date)
    target_note = validate_note(source_entry.note if note is UNSET else note)

    source_entry.bucket = target_source
    source_entry.amount = -target_amount
    source_entry.date = target_date
    source_entry.note = target_note
    source_entry.updated_by = actor
    source_entry.save(
        update_fields=["bucket", "amount", "date", "note", "updated_by", "updated_at"]
    )

    destination_entry.bucket = target_destination
    destination_entry.amount = target_amount
    destination_entry.date = target_date
    destination_entry.note = target_note
    destination_entry.updated_by = actor
    destination_entry.save(
        update_fields=["bucket", "amount", "date", "note", "updated_by", "updated_at"]
    )
    return source_entry, destination_entry


@transaction.atomic
def delete_transfer(transfer_group):
    source_entry, destination_entry = _load_transfer_legs(transfer_group)
    source_entry.delete()
    destination_entry.delete()


# --- Actual bank balance snapshots ---

@transaction.atomic
def record_bank_balance_snapshot(
    *,
    account,
    actual_balance,
    taken_at=None,
    note="",
    currency=None,
    actor=None,
):
    account = _require_saved_account(account, field="account")
    account_currency = validate_currency(account.currency)
    currency = validate_currency(account_currency if currency is None else currency)
    if currency != account_currency:
        raise ValidationError({"currency": "Snapshot currency must match the account."})
    actual_balance = validate_amount(actual_balance, allow_zero=True)
    note = validate_note(note)
    values = {
        "bank_account": account,
        "actual_balance": actual_balance,
        "currency": currency,
        "note": note,
        "created_by": actor,
    }
    if taken_at is not None:
        values["taken_at"] = validate_utc_datetime(taken_at)
    return ActualBankBalanceSnapshot.objects.create(**values)


@transaction.atomic
def delete_bank_balance_snapshot(snapshot):
    snapshot = _require_saved_snapshot(snapshot)
    snapshot.delete()


@transaction.atomic
def revert_to_bank_balance_snapshot(snapshot, *, note="", actor=None):
    snapshot = _require_saved_snapshot(snapshot)
    note = validate_note(note)
    if not note:
        ts = snapshot.taken_at.astimezone(datetime_timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
        note = f"Reverted to snapshot from {ts}"
    return record_bank_balance_snapshot(
        account=snapshot.bank_account,
        actual_balance=snapshot.actual_balance,
        note=note,
        currency=snapshot.currency,
        actor=actor,
    )


@transaction.atomic
def book_balance_gap_adjustment(
    *,
    account,
    bucket,
    label="Balance adjustment",
    date=None,
    note="",
    expected_gap=None,
    actor=None,
):
    account = _require_saved_account(account, field="account")
    bucket = _require_saved_bucket(bucket, field="bucket")
    if bucket.bank_account_id != account.pk:
        raise ValidationError(
            {"bucket": "Adjustment bucket must belong to the selected bank account."}
        )
    snapshot = selectors.account_latest_snapshot(account)
    if snapshot is None:
        raise ValidationError(
            {"account": "Record an actual bank balance snapshot before booking an adjustment."}
        )
    calculated = selectors.account_calculated_balance(account, currency=account.currency)
    gap = snapshot.actual_balance - calculated
    if expected_gap is not None:
        expected_gap = validate_amount(expected_gap, field="expected_gap", allow_zero=True)
        if gap != expected_gap:
            raise ValidationError(
                {
                    "expected_gap": (
                        "The balance gap has changed since this page loaded. "
                        "Please review the updated gap and try again."
                    )
                }
            )
    if gap == Decimal("0.00"):
        raise ValidationError(
            {"account": "This account already matches its latest actual bank balance."}
        )
    return record_external_entry(
        bucket=bucket,
        amount=gap,
        label=label,
        date=date,
        note=note,
        actor=actor,
    )


# --- Templates & Recurring Rules ---

def _require_saved_template(template, *, field="template"):
    if (
        not isinstance(template, TransactionTemplate)
        or template.pk is None
        or template._state.adding
        or not TransactionTemplate.objects.filter(pk=template.pk).exists()
    ):
        raise ValidationError({field: "Template must be saved."})
    return template


def _require_saved_recurring_rule(rule, *, field="rule"):
    if (
        not isinstance(rule, RecurringRule)
        or rule.pk is None
        or rule._state.adding
        or not RecurringRule.objects.filter(pk=rule.pk).exists()
    ):
        raise ValidationError({field: "Recurring rule must be saved."})
    return rule


def _normalize_template_or_rule_payload(
    *,
    kind,
    amount,
    bucket=None,
    source_bucket=None,
    destination_bucket=None,
    label="",
    note="",
    direction=None,
    allow_none_amount=False,
    include_direction=False,
):
    kind = validate_kind(kind)
    note = validate_note(note)
    if kind == "external":
        if bucket is None:
            raise ValidationError({"bucket": "A bucket is required for external items."})
        bucket = _require_saved_bucket(bucket, field="bucket")
        if amount is None:
            if not allow_none_amount:
                raise ValidationError({"amount": "Amount is required."})
            normalized_amount = None
        else:
            normalized_amount = validate_amount(amount)
        label = validate_label(label)
        result = {
            "kind": kind,
            "amount": normalized_amount,
            "bucket": bucket,
            "source_bucket": None,
            "destination_bucket": None,
            "label": label,
            "note": note,
        }
        if include_direction:
            if direction is None or direction == "":
                resolved_direction = (
                    TransactionTemplate.DIRECTION_INCOME
                    if normalized_amount is not None and normalized_amount > 0
                    else TransactionTemplate.DIRECTION_EXPENSE
                )
            else:
                resolved_direction = validate_direction(direction)
                if normalized_amount is not None:
                    if (
                        resolved_direction == TransactionTemplate.DIRECTION_EXPENSE
                        and normalized_amount > 0
                    ):
                        raise ValidationError(
                            {"amount": "Expense template amount must be negative."}
                        )
                    if (
                        resolved_direction == TransactionTemplate.DIRECTION_INCOME
                        and normalized_amount < 0
                    ):
                        raise ValidationError(
                            {"amount": "Income template amount must be positive."}
                        )
            result["direction"] = resolved_direction
        return result
    # transfer
    if source_bucket is None:
        raise ValidationError({"source_bucket": "A source bucket is required."})
    if destination_bucket is None:
        raise ValidationError({"destination_bucket": "A destination bucket is required."})
    source_bucket = _require_saved_bucket(source_bucket, field="source_bucket")
    destination_bucket = _require_saved_bucket(
        destination_bucket, field="destination_bucket"
    )
    if source_bucket.pk == destination_bucket.pk:
        raise ValidationError(
            {"destination_bucket": "Source and destination buckets must differ."}
        )
    if validate_currency(source_bucket.bank_account.currency) != validate_currency(
        destination_bucket.bank_account.currency
    ):
        raise ValidationError({"currency": "Transfers must use a single currency."})
    if amount is None:
        if not allow_none_amount:
            raise ValidationError({"amount": "Amount is required."})
        normalized_amount = None
    else:
        normalized_amount = _validate_transfer_amount(amount)
    result = {
        "kind": kind,
        "amount": normalized_amount,
        "bucket": None,
        "source_bucket": source_bucket,
        "destination_bucket": destination_bucket,
        "label": "",
        "note": note,
    }
    if include_direction:
        result["direction"] = ""
    return result


@transaction.atomic
def create_template(
    *,
    name,
    kind,
    amount=None,
    direction=None,
    bucket=None,
    source_bucket=None,
    destination_bucket=None,
    label="",
    note="",
    actor=None,
):
    name = validate_name(name)
    payload = _normalize_template_or_rule_payload(
        kind=kind,
        amount=amount,
        direction=direction,
        bucket=bucket,
        source_bucket=source_bucket,
        destination_bucket=destination_bucket,
        label=label,
        note=note,
        allow_none_amount=True,
        include_direction=True,
    )
    return TransactionTemplate.objects.create(
        name=name,
        created_by=actor,
        **payload,
    )


@transaction.atomic
def update_template(
    template,
    *,
    name=UNSET,
    kind=UNSET,
    amount=UNSET,
    direction=UNSET,
    bucket=UNSET,
    source_bucket=UNSET,
    destination_bucket=UNSET,
    label=UNSET,
    note=UNSET,
    actor=None,
):
    template = _require_saved_template(template)
    target_name = validate_name(template.name if name is UNSET else name)
    target_kind = template.kind if kind is UNSET else kind
    target_amount = template.amount if amount is UNSET else amount
    if direction is UNSET:
        if target_kind == TransactionTemplate.KIND_TRANSFER:
            target_direction = ""
        elif amount is not UNSET and target_amount is not None:
            target_direction = None  # Re-infer from the new amount sign.
        else:
            target_direction = template.direction
    else:
        target_direction = direction
    payload = _normalize_template_or_rule_payload(
        kind=target_kind,
        amount=target_amount,
        direction=target_direction,
        bucket=template.bucket if bucket is UNSET else bucket,
        source_bucket=template.source_bucket if source_bucket is UNSET else source_bucket,
        destination_bucket=(
            template.destination_bucket
            if destination_bucket is UNSET
            else destination_bucket
        ),
        label=template.label if label is UNSET else label,
        note=template.note if note is UNSET else note,
        allow_none_amount=True,
        include_direction=True,
    )
    template.name = target_name
    for field, value in payload.items():
        setattr(template, field, value)
    template.updated_by = actor
    template.save(
        update_fields=[
            "name",
            "kind",
            "direction",
            "amount",
            "bucket",
            "source_bucket",
            "destination_bucket",
            "label",
            "note",
            "updated_by",
            "updated_at",
        ]
    )
    return template


@transaction.atomic
def delete_template(template):
    template = _require_saved_template(template)
    template.delete()


@transaction.atomic
def execute_template(
    template,
    *,
    amount=UNSET,
    bucket=UNSET,
    source_bucket=UNSET,
    destination_bucket=UNSET,
    label=UNSET,
    date=None,
    note=UNSET,
    actor=None,
):
    template = _require_saved_template(template)
    target_note = template.note if note is UNSET else note
    target_amount = template.amount if amount is UNSET else amount
    if target_amount is None:
        raise ValidationError({"amount": "Enter an amount to execute this template."})
    if template.kind == TransactionTemplate.KIND_EXTERNAL:
        return record_external_entry(
            bucket=template.bucket if bucket is UNSET else bucket,
            amount=target_amount,
            label=template.label if label is UNSET else label,
            date=date,
            note=target_note,
            actor=actor,
        )
    return transfer_between_buckets(
        source=template.source_bucket if source_bucket is UNSET else source_bucket,
        destination=(
            template.destination_bucket
            if destination_bucket is UNSET
            else destination_bucket
        ),
        amount=target_amount,
        date=date,
        note=target_note,
        actor=actor,
    )


def _advance_next_run_date(rule, *, save=True):
    d = rule.next_run_date
    if d is None:
        return None
    handled_dates = set(
        RecurringOccurrence.objects.filter(
            rule=rule,
            scheduled_date__gte=d,
        ).values_list("scheduled_date", flat=True)
    )
    while d is not None and (rule.end_date is None or d <= rule.end_date):
        if d not in handled_dates:
            break
        d = recurrence.next_occurrence_date(
            d,
            frequency=rule.frequency,
            anchor_date=rule.start_date,
            monthly_day_rule=rule.monthly_day_rule,
        )
    if rule.end_date is not None and d is not None and d > rule.end_date:
        d = None
    if save and d != rule.next_run_date:
        rule.next_run_date = d
        rule.save(update_fields=["next_run_date", "updated_at"])
    else:
        rule.next_run_date = d
    return d


@transaction.atomic
def create_recurring_rule(
    *,
    name,
    kind,
    amount,
    frequency,
    start_date,
    monthly_day_rule=RecurringRule.MONTHLY_DAY_ANCHOR,
    posting_mode=RecurringRule.MODE_MANUAL,
    bucket=None,
    source_bucket=None,
    destination_bucket=None,
    label="",
    note="",
    end_date=None,
    is_active=True,
    actor=None,
):
    name = validate_name(name)
    frequency = validate_frequency(frequency)
    monthly_day_rule = validate_monthly_day_rule(monthly_day_rule)
    if frequency != RecurringRule.FREQUENCY_MONTHLY:
        monthly_day_rule = RecurringRule.MONTHLY_DAY_ANCHOR
    posting_mode = validate_posting_mode(posting_mode)
    if start_date is None:
        raise ValidationError({"start_date": "A start date is required."})
    start_date = validate_date(start_date, field="start_date")
    if end_date is not None:
        end_date = validate_date(end_date, field="end_date")
        if end_date < start_date:
            raise ValidationError(
                {"end_date": "End date must be on or after the start date."}
            )
    next_run_date = recurrence.first_occurrence_on_or_after(
        start_date,
        target_date=start_date,
        frequency=frequency,
        end_date=end_date,
        monthly_day_rule=monthly_day_rule,
    )
    if next_run_date is None:
        raise ValidationError(
            {"end_date": "No scheduled occurrence falls between the start date and end date."}
        )
    payload = _normalize_template_or_rule_payload(
        kind=kind,
        amount=amount,
        bucket=bucket,
        source_bucket=source_bucket,
        destination_bucket=destination_bucket,
        label=label,
        note=note,
    )
    return RecurringRule.objects.create(
        name=name,
        frequency=frequency,
        monthly_day_rule=monthly_day_rule,
        start_date=start_date,
        end_date=end_date,
        next_run_date=next_run_date,
        posting_mode=posting_mode,
        is_active=bool(is_active),
        created_by=actor,
        **payload,
    )


@transaction.atomic
def update_recurring_rule(
    rule,
    *,
    name=UNSET,
    kind=UNSET,
    amount=UNSET,
    frequency=UNSET,
    monthly_day_rule=UNSET,
    start_date=UNSET,
    end_date=UNSET,
    posting_mode=UNSET,
    is_active=UNSET,
    bucket=UNSET,
    source_bucket=UNSET,
    destination_bucket=UNSET,
    label=UNSET,
    note=UNSET,
    actor=None,
):
    rule = _require_saved_recurring_rule(rule)
    target_name = validate_name(rule.name if name is UNSET else name)
    target_frequency = (
        rule.frequency if frequency is UNSET else validate_frequency(frequency)
    )
    target_monthly_day_rule = (
        rule.monthly_day_rule
        if monthly_day_rule is UNSET
        else validate_monthly_day_rule(monthly_day_rule)
    )
    if target_frequency != RecurringRule.FREQUENCY_MONTHLY:
        target_monthly_day_rule = RecurringRule.MONTHLY_DAY_ANCHOR
    target_posting_mode = (
        rule.posting_mode
        if posting_mode is UNSET
        else validate_posting_mode(posting_mode)
    )
    target_start_date = (
        rule.start_date
        if start_date is UNSET
        else validate_date(start_date, field="start_date")
    )
    if end_date is UNSET:
        target_end_date = rule.end_date
    elif end_date is None:
        target_end_date = None
    else:
        target_end_date = validate_date(end_date, field="end_date")
    if target_end_date is not None and target_end_date < target_start_date:
        raise ValidationError(
            {"end_date": "End date must be on or after the start date."}
        )
    target_is_active = rule.is_active if is_active is UNSET else bool(is_active)

    payload = _normalize_template_or_rule_payload(
        kind=rule.kind if kind is UNSET else kind,
        amount=rule.amount if amount is UNSET else amount,
        bucket=rule.bucket if bucket is UNSET else bucket,
        source_bucket=rule.source_bucket if source_bucket is UNSET else source_bucket,
        destination_bucket=(
            rule.destination_bucket
            if destination_bucket is UNSET
            else destination_bucket
        ),
        label=rule.label if label is UNSET else label,
        note=rule.note if note is UNSET else note,
    )

    start_changed = target_start_date != rule.start_date
    freq_changed = target_frequency != rule.frequency
    monthly_rule_changed = target_monthly_day_rule != rule.monthly_day_rule
    end_changed = target_end_date != rule.end_date

    rule.name = target_name
    rule.frequency = target_frequency
    rule.monthly_day_rule = target_monthly_day_rule
    rule.start_date = target_start_date
    rule.end_date = target_end_date
    rule.posting_mode = target_posting_mode
    rule.is_active = target_is_active
    for field, value in payload.items():
        setattr(rule, field, value)

    if start_changed:
        rule.next_run_date = recurrence.first_occurrence_on_or_after(
            target_start_date,
            target_date=target_start_date,
            frequency=target_frequency,
            end_date=target_end_date,
            monthly_day_rule=target_monthly_day_rule,
        )
        _advance_next_run_date(rule, save=False)
    elif freq_changed or monthly_rule_changed:
        today = utc_today()
        anchor_target = max(today, rule.next_run_date or today)
        rule.next_run_date = recurrence.first_occurrence_on_or_after(
            target_start_date,
            target_date=anchor_target,
            frequency=target_frequency,
            end_date=target_end_date,
            monthly_day_rule=target_monthly_day_rule,
        )
        _advance_next_run_date(rule, save=False)
    elif end_changed:
        if (
            rule.next_run_date is not None
            and target_end_date is not None
            and rule.next_run_date > target_end_date
        ):
            rule.next_run_date = None
        elif rule.next_run_date is None:
            latest_occ = (
                RecurringOccurrence.objects.filter(rule=rule)
                .order_by("-scheduled_date")
                .values_list("scheduled_date", flat=True)
                .first()
            )
            if latest_occ is None:
                candidate = recurrence.first_occurrence_on_or_after(
                    target_start_date,
                    target_date=target_start_date,
                    frequency=target_frequency,
                    end_date=target_end_date,
                    monthly_day_rule=target_monthly_day_rule,
                )
            else:
                candidate = recurrence.first_occurrence_on_or_after(
                    target_start_date,
                    target_date=latest_occ,
                    frequency=target_frequency,
                    end_date=target_end_date,
                    monthly_day_rule=target_monthly_day_rule,
                )
                if candidate == latest_occ:
                    candidate = recurrence.next_occurrence_date(
                        candidate,
                        frequency=target_frequency,
                        anchor_date=target_start_date,
                        monthly_day_rule=target_monthly_day_rule,
                    )
            if (
                candidate is not None
                and target_end_date is not None
                and candidate > target_end_date
            ):
                candidate = None
            rule.next_run_date = candidate
            _advance_next_run_date(rule, save=False)

    rule.updated_by = actor
    rule.save(
        update_fields=[
            "name",
            "kind",
            "amount",
            "bucket",
            "source_bucket",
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
            "updated_by",
            "updated_at",
        ]
    )
    return rule


@transaction.atomic
def pause_recurring_rule(rule, *, actor=None):
    rule = _require_saved_recurring_rule(rule)
    rule.is_active = False
    rule.updated_by = actor
    rule.save(update_fields=["is_active", "updated_by", "updated_at"])
    return rule


@transaction.atomic
def resume_recurring_rule(rule, *, actor=None):
    rule = _require_saved_recurring_rule(rule)
    rule.is_active = True
    rule.updated_by = actor
    rule.save(update_fields=["is_active", "updated_by", "updated_at"])
    return rule


@transaction.atomic
def delete_recurring_rule(rule):
    rule = _require_saved_recurring_rule(rule)
    rule.delete()


@transaction.atomic
def post_recurring_occurrence(
    rule,
    *,
    scheduled_date=None,
    trigger=RecurringOccurrence.TRIGGER_MANUAL,
    actor=None,
):
    rule = _require_saved_recurring_rule(rule)
    rule = RecurringRule.objects.select_related(
        "bucket__bank_account",
        "source_bucket__bank_account",
        "destination_bucket__bank_account",
    ).get(pk=rule.pk)
    target_date = (
        rule.next_run_date
        if scheduled_date is None
        else validate_date(scheduled_date, field="scheduled_date")
    )
    if target_date is None:
        raise ValidationError({"scheduled_date": "No occurrence is due for this rule."})
    if not recurrence.is_scheduled_date(
        target_date,
        start_date=rule.start_date,
        frequency=rule.frequency,
        end_date=rule.end_date,
        monthly_day_rule=rule.monthly_day_rule,
    ):
        raise ValidationError(
            {"scheduled_date": "Date does not match this rule's schedule."}
        )

    existing = RecurringOccurrence.objects.filter(
        rule=rule, scheduled_date=target_date
    ).first()
    if existing is not None:
        if existing.status == RecurringOccurrence.STATUS_POSTED:
            _advance_next_run_date(rule)
            return existing, False
        raise ValidationError(
            {"scheduled_date": "This occurrence was already skipped."}
        )

    try:
        with transaction.atomic():
            occurrence = RecurringOccurrence.objects.create(
                rule=rule,
                scheduled_date=target_date,
                status=RecurringOccurrence.STATUS_POSTED,
                trigger=trigger,
                executed_by=actor,
            )
    except IntegrityError:
        existing = RecurringOccurrence.objects.get(
            rule=rule, scheduled_date=target_date
        )
        if existing.status == RecurringOccurrence.STATUS_POSTED:
            _advance_next_run_date(rule)
            return existing, False
        raise ValidationError(
            {"scheduled_date": "This occurrence was already skipped."}
        )

    if rule.kind == RecurringRule.KIND_EXTERNAL:
        entry = record_external_entry(
            bucket=rule.bucket,
            amount=rule.amount,
            label=rule.label,
            date=target_date,
            note=rule.note,
            actor=actor,
        )
        occurrence.ledger_entry = entry
        occurrence.save(update_fields=["ledger_entry"])
    else:
        source_entry, _ = transfer_between_buckets(
            source=rule.source_bucket,
            destination=rule.destination_bucket,
            amount=rule.amount,
            date=target_date,
            note=rule.note,
            actor=actor,
        )
        occurrence.transfer_group = source_entry.transfer_group
        occurrence.save(update_fields=["transfer_group"])

    _advance_next_run_date(rule)
    return occurrence, True


@transaction.atomic
def skip_recurring_occurrence(rule, *, scheduled_date=None, actor=None):
    rule = _require_saved_recurring_rule(rule)
    rule = RecurringRule.objects.get(pk=rule.pk)
    target_date = (
        rule.next_run_date
        if scheduled_date is None
        else validate_date(scheduled_date, field="scheduled_date")
    )
    if target_date is None:
        raise ValidationError({"scheduled_date": "No occurrence is due for this rule."})
    if not recurrence.is_scheduled_date(
        target_date,
        start_date=rule.start_date,
        frequency=rule.frequency,
        end_date=rule.end_date,
        monthly_day_rule=rule.monthly_day_rule,
    ):
        raise ValidationError(
            {"scheduled_date": "Date does not match this rule's schedule."}
        )

    existing = RecurringOccurrence.objects.filter(
        rule=rule, scheduled_date=target_date
    ).first()
    if existing is not None:
        if existing.status == RecurringOccurrence.STATUS_SKIPPED:
            _advance_next_run_date(rule)
            return existing, False
        raise ValidationError(
            {"scheduled_date": "This occurrence was already posted."}
        )

    try:
        with transaction.atomic():
            occurrence = RecurringOccurrence.objects.create(
                rule=rule,
                scheduled_date=target_date,
                status=RecurringOccurrence.STATUS_SKIPPED,
                trigger=RecurringOccurrence.TRIGGER_MANUAL,
                executed_by=actor,
            )
    except IntegrityError:
        existing = RecurringOccurrence.objects.get(
            rule=rule, scheduled_date=target_date
        )
        if existing.status == RecurringOccurrence.STATUS_SKIPPED:
            _advance_next_run_date(rule)
            return existing, False
        raise ValidationError(
            {"scheduled_date": "This occurrence was already posted."}
        )

    _advance_next_run_date(rule)
    return occurrence, True


def run_due_automatic_rules(*, as_of=None):
    if as_of is None:
        as_of_date = utc_today()
    elif isinstance(as_of, datetime):
        as_of_date = validate_utc_datetime(as_of, field="as_of").date()
    elif isinstance(as_of, date_type):
        as_of_date = as_of
    else:
        raise ValidationError({"as_of": "A valid UTC date or datetime is required."})

    rules = list(
        RecurringRule.objects.filter(
            is_active=True,
            posting_mode=RecurringRule.MODE_AUTOMATIC,
            next_run_date__isnull=False,
            next_run_date__lte=as_of_date,
        )
        .select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
        )
        .order_by("next_run_date", "pk")
    )

    posted_occurrences = []
    already_handled_count = 0
    errors = []

    for rule in rules:
        try:
            existing_dates = set(
                RecurringOccurrence.objects.filter(
                    rule=rule,
                    scheduled_date__gte=rule.next_run_date,
                ).values_list("scheduled_date", flat=True)
            )
            due_dates = list(
                recurrence.iter_due_dates(
                    rule.next_run_date,
                    as_of_date=as_of_date,
                    frequency=rule.frequency,
                    anchor_date=rule.start_date,
                    end_date=rule.end_date,
                    monthly_day_rule=rule.monthly_day_rule,
                )
            )
            for due_date in due_dates:
                if due_date in existing_dates:
                    already_handled_count += 1
                    continue
                occurrence, created = post_recurring_occurrence(
                    rule,
                    scheduled_date=due_date,
                    trigger=RecurringOccurrence.TRIGGER_AUTOMATIC,
                    actor=None,
                )
                if created:
                    posted_occurrences.append(occurrence)
                else:
                    already_handled_count += 1
            rule.refresh_from_db(fields=["next_run_date"])
            _advance_next_run_date(rule)
        except Exception as exc:
            errors.append(
                {
                    "rule_id": rule.pk,
                    "rule_name": rule.name,
                    "error": str(exc),
                }
            )

    return {
        "as_of_date": as_of_date,
        "posted_count": len(posted_occurrences),
        "already_handled_count": already_handled_count,
        "posted_occurrences": posted_occurrences,
        "errors": errors,
    }


# --- Selector & timezone facades ---

def bucket_balance(bucket, *, currency="EUR"):
    return selectors.bucket_balance(bucket, currency=currency)


def account_calculated_balance(account, *, currency="EUR"):
    return selectors.account_calculated_balance(account, currency=currency)


def account_latest_snapshot(account):
    return selectors.account_latest_snapshot(account)


def account_snapshot_history(account):
    return selectors.account_snapshot_history(account)


def system_total(*, currency="EUR"):
    return selectors.system_total(currency=currency)


def bucket_read_model(bucket, *, currency="EUR"):
    return selectors.bucket_read_model(bucket, currency=currency)


def account_read_model(account, *, currency="EUR"):
    return selectors.account_read_model(account, currency=currency)


def set_display_timezone(value):
    return timezones.set_display_timezone(value)


def get_display_timezone():
    return timezones.get_display_timezone()


def to_display_timezone(value, *, timezone_name=None):
    return timezones.to_display_timezone(value, timezone_name=timezone_name)
