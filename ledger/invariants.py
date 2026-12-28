from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError

from ledger.models import ActualBankBalanceSnapshot, LedgerEntry
from ledger.validations import validate_amount, validate_currency, validate_label


def find_invariant_violations():
    violations = []
    entries = list(
        LedgerEntry.objects.select_related("bucket__bank_account").order_by("pk")
    )
    groups = defaultdict(list)
    for entry in entries:
        try:
            validate_amount(entry.amount)
        except ValidationError as error:
            violations.append(f"entry {entry.pk}: {error.messages}")
        try:
            validate_currency(entry.bucket.bank_account.currency)
        except ValidationError as error:
            violations.append(f"entry {entry.pk}: {error.messages}")
        if entry.transfer_group is None:
            try:
                validate_label(entry.label)
            except ValidationError as error:
                violations.append(f"entry {entry.pk}: {error.messages}")
        else:
            groups[entry.transfer_group].append(entry)

    for group, legs in groups.items():
        if len(legs) != 2:
            violations.append(
                f"transfer group {group} has {len(legs)} legs instead of two"
            )
            continue
        total = sum((leg.amount for leg in legs), Decimal("0.00"))
        if total != 0:
            violations.append(f"unbalanced transfer group {group}")
        if any(leg.label != "" for leg in legs):
            violations.append(f"transfer group {group} has a nonblank label")
        if legs[0].bucket_id == legs[1].bucket_id:
            violations.append(f"transfer group {group} uses the same bucket for both legs")

    snapshots = list(
        ActualBankBalanceSnapshot.objects.select_related("bank_account").order_by("pk")
    )
    for snapshot in snapshots:
        try:
            validate_amount(snapshot.actual_balance, allow_zero=True)
        except ValidationError as error:
            violations.append(f"snapshot {snapshot.pk}: {error.messages}")
        snap_currency = None
        acct_currency = None
        try:
            snap_currency = validate_currency(snapshot.currency)
        except ValidationError as error:
            violations.append(f"snapshot {snapshot.pk}: {error.messages}")
        try:
            acct_currency = validate_currency(snapshot.bank_account.currency)
        except ValidationError as error:
            violations.append(f"snapshot {snapshot.pk}: {error.messages}")
        if (
            snap_currency is not None
            and acct_currency is not None
            and snap_currency != acct_currency
        ):
            violations.append(
                f"snapshot {snapshot.pk}: currency {snap_currency} does not match "
                f"account currency {acct_currency}"
            )

    return violations
