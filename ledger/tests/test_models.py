from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase

from ledger.models import BankAccount, Bucket, LedgerEntry


class BankAccountBucketEntryModelTests(TestCase):
    def test_bucket_belongs_to_exactly_one_bank_account(self):
        account = BankAccount.objects.create(name="Everyday", currency="EUR")
        bucket = Bucket.objects.create(name="Groceries", bank_account=account)

        self.assertEqual(bucket.bank_account, account)
        self.assertEqual(account.buckets.get(), bucket)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Bucket.objects.create(name="Invalid", bank_account=None)

    def test_signed_entries_determine_virtual_bucket_balance(self):
        account = BankAccount.objects.create(name="Everyday", currency="EUR")
        bucket = Bucket.objects.create(name="Groceries", bank_account=account)

        income = LedgerEntry.objects.create(
            bucket=bucket,
            amount=Decimal("100.00"),
            date=date(2026, 12, 1),
            label="Income",
        )
        spending = LedgerEntry.objects.create(
            bucket=bucket,
            amount=Decimal("-25.00"),
            date=date(2026, 12, 2),
            label="Supermarket",
        )

        self.assertGreater(income.amount, 0)
        self.assertLess(spending.amount, 0)
        self.assertEqual(bucket.balance, Decimal("75.00"))

    def test_zero_amount_entry_is_rejected(self):
        account = BankAccount.objects.create(name="Everyday", currency="EUR")
        bucket = Bucket.objects.create(name="Groceries", bank_account=account)

        with self.assertRaises(IntegrityError), transaction.atomic():
            LedgerEntry.objects.create(
                bucket=bucket,
                amount=Decimal("0.00"),
                label="Invalid",
            )

    def test_account_currency_is_enforced_by_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            BankAccount.objects.create(name="Everyday", currency="USD")

    def test_entry_classification_is_enforced_by_database(self):
        from uuid import uuid4

        account = BankAccount.objects.create(name="Everyday", currency="EUR")
        bucket = Bucket.objects.create(name="Groceries", bank_account=account)

        with self.assertRaises(IntegrityError), transaction.atomic():
            LedgerEntry.objects.create(
                bucket=bucket,
                amount=Decimal("10.00"),
                label="",
            )

        with self.assertRaises(IntegrityError), transaction.atomic():
            LedgerEntry.objects.create(
                bucket=bucket,
                amount=Decimal("10.00"),
                label="Should be blank",
                transfer_group=uuid4(),
            )
