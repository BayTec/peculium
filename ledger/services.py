from datetime import timezone as datetime_timezone
from decimal import Decimal
from uuid import UUID, uuid4

from django.core.exceptions import ValidationError
from django.db import transaction

from ledger import selectors, timezones
from ledger.models import (
    ActualBankBalanceSnapshot,
    BankAccount,
    Bucket,
    LedgerEntry,
)
from ledger.validations import (
    validate_amount,
    validate_currency,
    validate_date,
    validate_label,
    validate_name,
    validate_note,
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
