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
