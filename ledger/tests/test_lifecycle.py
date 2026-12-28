from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from ledger import services
from ledger.models import BankAccount, Bucket


class AccountAndBucketLifecycleTests(TestCase):
    def test_creating_account_does_not_force_protected_bucket(self):
        account = services.create_account(name="Checking")

        self.assertEqual(account.currency, "EUR")
        self.assertFalse(account.archived)
        self.assertEqual(account.buckets.count(), 0)

    def test_account_create_rename_archive_unarchive(self):
        account = services.create_account(name="Checking")
        services.rename_account(account, "Main Checking")
        account.refresh_from_db()
        self.assertEqual(account.name, "Main Checking")

        services.archive_account(account)
        account.refresh_from_db()
        self.assertTrue(account.archived)

        services.unarchive_account(account)
        account.refresh_from_db()
        self.assertFalse(account.archived)

    def test_account_validation_rejects_invalid_name_or_currency(self):
        with self.assertRaises(ValidationError) as raised:
            services.create_account(name="   ")
        self.assertIn("name", raised.exception.message_dict)

        with self.assertRaises(ValidationError) as raised:
            services.create_account(name="USD Account", currency="USD")
        self.assertIn("currency", raised.exception.message_dict)

    def test_bucket_create_rename_archive_unarchive(self):
        account = services.create_account(name="Checking")
        bucket = services.create_bucket(bank_account=account, name="Food")

        services.rename_bucket(bucket, "Groceries")
        bucket.refresh_from_db()
        self.assertEqual(bucket.name, "Groceries")

        services.archive_bucket(bucket)
        bucket.refresh_from_db()
        self.assertTrue(bucket.archived)

        services.unarchive_bucket(bucket)
        bucket.refresh_from_db()
        self.assertFalse(bucket.archived)

    def test_empty_bucket_can_be_deleted(self):
        account = services.create_account(name="Checking")
        bucket = services.create_bucket(bank_account=account, name="Temp")

        services.delete_bucket(bucket)

        self.assertFalse(Bucket.objects.filter(pk=bucket.pk).exists())

    def test_bucket_with_entries_cannot_be_deleted(self):
        account = services.create_account(name="Checking")
        bucket = services.create_bucket(bank_account=account, name="Groceries")
        services.record_external_entry(
            bucket=bucket,
            amount=Decimal("-15.00"),
            label="Market",
        )

        with self.assertRaises(ValidationError) as raised:
            services.delete_bucket(bucket)

        self.assertIn("bucket", raised.exception.message_dict)
        self.assertTrue(Bucket.objects.filter(pk=bucket.pk).exists())

    def test_empty_account_and_account_with_empty_buckets_can_be_deleted(self):
        empty = services.create_account(name="Empty")
        services.delete_account(empty)
        self.assertFalse(BankAccount.objects.filter(pk=empty.pk).exists())

        with_empty_bucket = services.create_account(name="Unused")
        bucket = services.create_bucket(bank_account=with_empty_bucket, name="Sub")
        services.delete_account(with_empty_bucket)
        self.assertFalse(BankAccount.objects.filter(pk=with_empty_bucket.pk).exists())
        self.assertFalse(Bucket.objects.filter(pk=bucket.pk).exists())

    def test_account_with_entries_cannot_be_deleted(self):
        account = services.create_account(name="Checking")
        bucket = services.create_bucket(bank_account=account, name="Groceries")
        services.record_external_entry(
            bucket=bucket,
            amount=Decimal("100.00"),
            label="Income",
        )

        with self.assertRaises(ValidationError) as raised:
            services.delete_account(account)

        self.assertIn("account", raised.exception.message_dict)
        self.assertTrue(BankAccount.objects.filter(pk=account.pk).exists())

    def test_account_with_snapshots_cannot_be_deleted(self):
        account = services.create_account(name="Checking")
        services.record_bank_balance_snapshot(
            account=account,
            actual_balance=Decimal("250.00"),
        )

        with self.assertRaises(ValidationError) as raised:
            services.delete_account(account)

        self.assertIn("account", raised.exception.message_dict)
        self.assertTrue(BankAccount.objects.filter(pk=account.pk).exists())
