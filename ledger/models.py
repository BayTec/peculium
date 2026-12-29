from django.conf import settings
from django.db import models
from django.utils import timezone


def utc_today():
    return timezone.now().date()


class BankAccount(models.Model):
    name = models.CharField(max_length=100)
    currency = models.CharField(max_length=3, default="EUR")
    archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(currency="EUR"),
                name="bank_account_currency_eur",
            ),
        ]

    def __str__(self):
        return self.name


class Bucket(models.Model):
    bank_account = models.ForeignKey(
        BankAccount,
        on_delete=models.PROTECT,
        related_name="buckets",
    )
    name = models.CharField(max_length=100)
    archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.bank_account.name} / {self.name}"

    @property
    def balance(self):
        from ledger.selectors import bucket_balance

        return bucket_balance(self)


class LedgerEntry(models.Model):
    bucket = models.ForeignKey(
        Bucket,
        on_delete=models.PROTECT,
        related_name="entries",
    )
    amount = models.DecimalField(max_digits=19, decimal_places=2)
    date = models.DateField(default=utc_today)
    label = models.CharField(max_length=255, blank=True, default="")
    note = models.TextField(blank=True, default="")
    transfer_group = models.UUIDField(null=True, blank=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="created_ledger_entries",
        null=True,
        blank=True,
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="updated_ledger_entries",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["date"], name="ledger_entry_date_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(amount=0),
                name="ledger_entry_amount_nonzero",
            ),
            models.CheckConstraint(
                condition=(
                    (models.Q(transfer_group__isnull=False) & models.Q(label=""))
                    | (models.Q(transfer_group__isnull=True) & ~models.Q(label=""))
                ),
                name="ledger_entry_classification",
            ),
        ]


class ActualBankBalanceSnapshot(models.Model):
    bank_account = models.ForeignKey(
        BankAccount,
        on_delete=models.PROTECT,
        related_name="bank_balance_snapshots",
    )
    actual_balance = models.DecimalField(max_digits=19, decimal_places=2)
    currency = models.CharField(max_length=3, default="EUR")
    taken_at = models.DateTimeField(default=timezone.now)
    note = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="bank_balance_snapshots",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(currency="EUR"),
                name="bank_balance_snapshot_currency_eur",
            ),
        ]


class DisplayTimezonePreference(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    timezone = models.CharField(max_length=64, default="UTC")
    updated_at = models.DateTimeField(auto_now=True)


class TransactionTemplate(models.Model):
    KIND_EXTERNAL = "external"
    KIND_TRANSFER = "transfer"
    KIND_CHOICES = [
        (KIND_EXTERNAL, "External transaction"),
        (KIND_TRANSFER, "Internal transfer"),
    ]

    DIRECTION_EXPENSE = "expense"
    DIRECTION_INCOME = "income"
    DIRECTION_CHOICES = [
        (DIRECTION_EXPENSE, "Expense (−)"),
        (DIRECTION_INCOME, "Income (+)"),
    ]

    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    direction = models.CharField(
        max_length=16,
        choices=DIRECTION_CHOICES,
        blank=True,
        default="",
    )
    amount = models.DecimalField(
        max_digits=19,
        decimal_places=2,
        null=True,
        blank=True,
    )
    bucket = models.ForeignKey(
        Bucket,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="external_templates",
    )
    source_bucket = models.ForeignKey(
        Bucket,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="outgoing_transfer_templates",
    )
    destination_bucket = models.ForeignKey(
        Bucket,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="incoming_transfer_templates",
    )
    label = models.CharField(max_length=255, blank=True, default="")
    note = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="created_templates",
        null=True,
        blank=True,
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="updated_templates",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__isnull=True) | ~models.Q(amount=0),
                name="template_amount_nonzero",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(kind="external")
                        & models.Q(bucket__isnull=False)
                        & models.Q(source_bucket__isnull=True)
                        & models.Q(destination_bucket__isnull=True)
                        & models.Q(direction__in=("expense", "income"))
                        & ~models.Q(label="")
                        & (
                            models.Q(amount__isnull=True)
                            | (models.Q(direction="expense") & models.Q(amount__lt=0))
                            | (models.Q(direction="income") & models.Q(amount__gt=0))
                        )
                    )
                    | (
                        models.Q(kind="transfer")
                        & models.Q(bucket__isnull=True)
                        & models.Q(source_bucket__isnull=False)
                        & models.Q(destination_bucket__isnull=False)
                        & models.Q(label="")
                        & models.Q(direction="")
                        & (models.Q(amount__isnull=True) | models.Q(amount__gt=0))
                        & ~models.Q(source_bucket=models.F("destination_bucket"))
                    )
                ),
                name="template_kind_consistency",
            ),
        ]

    def __str__(self):
        return self.name


class RecurringRule(models.Model):
    KIND_EXTERNAL = "external"
    KIND_TRANSFER = "transfer"
    KIND_CHOICES = [
        (KIND_EXTERNAL, "External transaction"),
        (KIND_TRANSFER, "Internal transfer"),
    ]

    FREQUENCY_DAILY = "daily"
    FREQUENCY_WEEKLY = "weekly"
    FREQUENCY_MONTHLY = "monthly"
    FREQUENCY_YEARLY = "yearly"
    FREQUENCY_CHOICES = [
        (FREQUENCY_DAILY, "Daily"),
        (FREQUENCY_WEEKLY, "Weekly"),
        (FREQUENCY_MONTHLY, "Monthly"),
        (FREQUENCY_YEARLY, "Yearly"),
    ]

    MONTHLY_DAY_ANCHOR = "anchor"
    MONTHLY_DAY_FIRST = "first"
    MONTHLY_DAY_LAST = "last"
    MONTHLY_DAY_RULE_CHOICES = [
        (MONTHLY_DAY_ANCHOR, "Same day as start date"),
        (MONTHLY_DAY_FIRST, "First day of month"),
        (MONTHLY_DAY_LAST, "Last day of month"),
    ]

    MODE_MANUAL = "manual"
    MODE_AUTOMATIC = "automatic"
    MODE_CHOICES = [
        (MODE_MANUAL, "Manual (due list)"),
        (MODE_AUTOMATIC, "Automatic (UTC scheduler)"),
    ]

    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    amount = models.DecimalField(max_digits=19, decimal_places=2)
    bucket = models.ForeignKey(
        Bucket,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="external_recurring_rules",
    )
    source_bucket = models.ForeignKey(
        Bucket,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="outgoing_transfer_recurring_rules",
    )
    destination_bucket = models.ForeignKey(
        Bucket,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="incoming_transfer_recurring_rules",
    )
    label = models.CharField(max_length=255, blank=True, default="")
    note = models.TextField(blank=True, default="")
    frequency = models.CharField(max_length=16, choices=FREQUENCY_CHOICES)
    monthly_day_rule = models.CharField(
        max_length=16,
        choices=MONTHLY_DAY_RULE_CHOICES,
        default=MONTHLY_DAY_ANCHOR,
    )
    start_date = models.DateField(default=utc_today)
    end_date = models.DateField(null=True, blank=True)
    next_run_date = models.DateField(null=True, blank=True, db_index=True)
    posting_mode = models.CharField(
        max_length=16,
        choices=MODE_CHOICES,
        default=MODE_MANUAL,
    )
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="created_recurring_rules",
        null=True,
        blank=True,
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="updated_recurring_rules",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(amount=0),
                name="recurring_rule_amount_nonzero",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(kind="external")
                        & models.Q(bucket__isnull=False)
                        & models.Q(source_bucket__isnull=True)
                        & models.Q(destination_bucket__isnull=True)
                        & ~models.Q(label="")
                    )
                    | (
                        models.Q(kind="transfer")
                        & models.Q(amount__gt=0)
                        & models.Q(bucket__isnull=True)
                        & models.Q(source_bucket__isnull=False)
                        & models.Q(destination_bucket__isnull=False)
                        & models.Q(label="")
                        & ~models.Q(source_bucket=models.F("destination_bucket"))
                    )
                ),
                name="recurring_rule_kind_consistency",
            ),
            models.CheckConstraint(
                condition=models.Q(frequency__in=("daily", "weekly", "monthly", "yearly")),
                name="recurring_rule_valid_frequency",
            ),
            models.CheckConstraint(
                condition=models.Q(monthly_day_rule__in=("anchor", "first", "last")),
                name="recurring_rule_valid_monthly_day_rule",
            ),
            models.CheckConstraint(
                condition=models.Q(frequency="monthly")
                | models.Q(monthly_day_rule="anchor"),
                name="recurring_rule_monthly_day_rule_consistency",
            ),
            models.CheckConstraint(
                condition=models.Q(posting_mode__in=("manual", "automatic")),
                name="recurring_rule_valid_posting_mode",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(end_date__isnull=True)
                    | models.Q(end_date__gte=models.F("start_date"))
                ),
                name="recurring_rule_end_date_gte_start",
            ),
        ]

    def __str__(self):
        return self.name


class RecurringOccurrence(models.Model):
    STATUS_POSTED = "posted"
    STATUS_SKIPPED = "skipped"
    STATUS_CHOICES = [
        (STATUS_POSTED, "Posted"),
        (STATUS_SKIPPED, "Skipped"),
    ]

    TRIGGER_MANUAL = "manual"
    TRIGGER_AUTOMATIC = "automatic"
    TRIGGER_CHOICES = [
        (TRIGGER_MANUAL, "Manual"),
        (TRIGGER_AUTOMATIC, "Automatic"),
    ]

    rule = models.ForeignKey(
        RecurringRule,
        on_delete=models.CASCADE,
        related_name="occurrences",
    )
    scheduled_date = models.DateField(db_index=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES)
    trigger = models.CharField(max_length=16, choices=TRIGGER_CHOICES)
    ledger_entry = models.ForeignKey(
        LedgerEntry,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recurring_occurrences",
    )
    transfer_group = models.UUIDField(null=True, blank=True, db_index=True)
    executed_at = models.DateTimeField(default=timezone.now)
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="executed_recurring_occurrences",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "scheduled_date"],
                name="unique_recurring_occurrence_per_date",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=("posted", "skipped")),
                name="recurring_occurrence_valid_status",
            ),
            models.CheckConstraint(
                condition=models.Q(trigger__in=("manual", "automatic")),
                name="recurring_occurrence_valid_trigger",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(status="skipped")
                        & models.Q(ledger_entry__isnull=True)
                        & models.Q(transfer_group__isnull=True)
                    )
                    | (
                        models.Q(status="posted")
                        & ~(
                            models.Q(ledger_entry__isnull=False)
                            & models.Q(transfer_group__isnull=False)
                        )
                    )
                ),
                name="recurring_occurrence_status_consistency",
            ),
        ]

    def __str__(self):
        return f"{self.rule.name} ({self.scheduled_date.isoformat()} - {self.status})"
