from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError

from ledger.models import (
    ActualBankBalanceSnapshot,
    LedgerEntry,
    RecurringOccurrence,
    RecurringRule,
    TransactionTemplate,
)
from ledger.validations import (
    validate_amount,
    validate_currency,
    validate_direction,
    validate_frequency,
    validate_kind,
    validate_label,
    validate_monthly_day_rule,
    validate_name,
    validate_posting_mode,
)


def _check_template_or_rule(obj, prefix, *, allow_none_amount=False, check_direction=False):
    violations = []
    try:
        validate_name(obj.name)
    except ValidationError as error:
        violations.append(f"{prefix}: {error.messages}")

    try:
        kind = validate_kind(obj.kind)
    except ValidationError as error:
        violations.append(f"{prefix}: {error.messages}")
        return violations

    if obj.amount is None:
        if not allow_none_amount:
            violations.append(f"{prefix}: amount must not be blank")
        amount = None
    else:
        try:
            amount = validate_amount(obj.amount)
        except ValidationError as error:
            violations.append(f"{prefix}: {error.messages}")
            amount = None

    if kind == "external":
        if check_direction:
            try:
                direction = validate_direction(obj.direction)
            except ValidationError as error:
                violations.append(f"{prefix}: {error.messages}")
                direction = None
            if amount is not None and direction == "expense" and amount > 0:
                violations.append(f"{prefix}: expense template amount must be negative")
            if amount is not None and direction == "income" and amount < 0:
                violations.append(f"{prefix}: income template amount must be positive")
        if obj.bucket_id is None:
            violations.append(f"{prefix}: external item is missing a bucket")
        else:
            try:
                validate_currency(obj.bucket.bank_account.currency)
            except ValidationError as error:
                violations.append(f"{prefix}: {error.messages}")
        if obj.source_bucket_id is not None or obj.destination_bucket_id is not None:
            violations.append(f"{prefix}: external item must not set transfer buckets")
        try:
            validate_label(obj.label)
        except ValidationError as error:
            violations.append(f"{prefix}: {error.messages}")
    else:
        if check_direction and obj.direction != "":
            violations.append(f"{prefix}: transfer template must have a blank direction")
        if amount is not None and amount <= 0:
            violations.append(f"{prefix}: transfer amount must be positive")
        if obj.bucket_id is not None:
            violations.append(f"{prefix}: transfer item must not set external bucket")
        if obj.source_bucket_id is None or obj.destination_bucket_id is None:
            violations.append(f"{prefix}: transfer item must set both source and destination buckets")
        else:
            if obj.source_bucket_id == obj.destination_bucket_id:
                violations.append(f"{prefix}: transfer source and destination buckets must differ")
            src_cur = None
            dst_cur = None
            try:
                src_cur = validate_currency(obj.source_bucket.bank_account.currency)
            except ValidationError as error:
                violations.append(f"{prefix}: {error.messages}")
            try:
                dst_cur = validate_currency(obj.destination_bucket.bank_account.currency)
            except ValidationError as error:
                violations.append(f"{prefix}: {error.messages}")
            if src_cur is not None and dst_cur is not None and src_cur != dst_cur:
                violations.append(f"{prefix}: transfer buckets must share the same currency")
        if obj.label != "":
            violations.append(f"{prefix}: transfer item must have a blank label")
    return violations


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

    templates = list(
        TransactionTemplate.objects.select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
        ).order_by("pk")
    )
    for template in templates:
        violations.extend(
            _check_template_or_rule(
                template,
                f"template {template.pk}",
                allow_none_amount=True,
                check_direction=True,
            )
        )

    rules = list(
        RecurringRule.objects.select_related(
            "bucket__bank_account",
            "source_bucket__bank_account",
            "destination_bucket__bank_account",
        ).order_by("pk")
    )
    for rule in rules:
        prefix = f"recurring rule {rule.pk}"
        violations.extend(_check_template_or_rule(rule, prefix))
        try:
            validate_frequency(rule.frequency)
        except ValidationError as error:
            violations.append(f"{prefix}: {error.messages}")
        try:
            monthly_day_rule = validate_monthly_day_rule(rule.monthly_day_rule)
        except ValidationError as error:
            violations.append(f"{prefix}: {error.messages}")
            monthly_day_rule = None
        if (
            monthly_day_rule is not None
            and rule.frequency != RecurringRule.FREQUENCY_MONTHLY
            and monthly_day_rule != RecurringRule.MONTHLY_DAY_ANCHOR
        ):
            violations.append(
                f"{prefix}: non-monthly rule must use anchor monthly_day_rule"
            )
        try:
            validate_posting_mode(rule.posting_mode)
        except ValidationError as error:
            violations.append(f"{prefix}: {error.messages}")
        if rule.end_date is not None and rule.end_date < rule.start_date:
            violations.append(f"{prefix}: end_date precedes start_date")

    occurrences = list(
        RecurringOccurrence.objects.select_related("rule", "ledger_entry").order_by("pk")
    )
    for occ in occurrences:
        prefix = f"recurring occurrence {occ.pk}"
        if occ.status not in (
            RecurringOccurrence.STATUS_POSTED,
            RecurringOccurrence.STATUS_SKIPPED,
        ):
            violations.append(f"{prefix}: invalid status {occ.status!r}")
        if occ.trigger not in (
            RecurringOccurrence.TRIGGER_MANUAL,
            RecurringOccurrence.TRIGGER_AUTOMATIC,
        ):
            violations.append(f"{prefix}: invalid trigger {occ.trigger!r}")
        if occ.status == RecurringOccurrence.STATUS_SKIPPED:
            if occ.ledger_entry_id is not None or occ.transfer_group is not None:
                violations.append(f"{prefix}: skipped occurrence must not link ledger entries")
        else:
            if occ.ledger_entry_id is not None and occ.transfer_group is not None:
                violations.append(
                    f"{prefix}: posted occurrence must not link both ledger_entry and transfer_group"
                )
        if occ.ledger_entry_id is not None and occ.ledger_entry is not None:
            if occ.ledger_entry.transfer_group is not None:
                violations.append(
                    f"{prefix}: linked ledger_entry must be an external entry"
                )

    return violations
