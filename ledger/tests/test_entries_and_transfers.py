from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from ledger import services
from ledger.models import BankAccount, Bucket, LedgerEntry


class ExternalEntryTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="alice", password="pw")
        self.other_user = get_user_model().objects.create_user(username="bob", password="pw")
        self.account = services.create_account(name="Checking")
        self.bucket = services.create_bucket(bank_account=self.account, name="Main")
        self.other_bucket = services.create_bucket(bank_account=self.account, name="Food")

    def test_record_external_income_and_spending(self):
        income = services.record_external_entry(
            bucket=self.bucket,
            amount=Decimal("100.00"),
            label="Salary",
            date=date(2026, 12, 1),
            note="Monthly pay",
            actor=self.user,
        )
        spending = services.record_external_entry(
            bucket=self.other_bucket,
            amount=Decimal("-30.00"),
            label="Groceries",
            date=date(2026, 12, 2),
            actor=self.user,
        )

        self.assertEqual(income.created_by, self.user)
        self.assertEqual(income.note, "Monthly pay")
        self.assertEqual(spending.label, "Groceries")
        self.assertEqual(services.bucket_balance(self.bucket), Decimal("100.00"))
        self.assertEqual(services.bucket_balance(self.other_bucket), Decimal("-30.00"))
        self.assertEqual(services.account_calculated_balance(self.account), Decimal("70.00"))
        self.assertEqual(services.system_total(), Decimal("70.00"))

    def test_update_and_delete_external_entry(self):
        entry = services.record_external_entry(
            bucket=self.bucket,
            amount=Decimal("-25.00"),
            label="Coffee",
            date=date(2026, 12, 1),
            actor=self.user,
        )

        updated = services.update_external_entry(
            entry,
            bucket=self.other_bucket,
            amount=Decimal("-40.00"),
            label="Dinner",
            date=date(2026, 12, 3),
            note="With friends",
            actor=self.other_user,
        )

        updated.refresh_from_db()
        self.assertEqual(updated.bucket, self.other_bucket)
        self.assertEqual(updated.amount, Decimal("-40.00"))
        self.assertEqual(updated.label, "Dinner")
        self.assertEqual(updated.date, date(2026, 12, 3))
        self.assertEqual(updated.note, "With friends")
        self.assertEqual(updated.created_by, self.user)
        self.assertEqual(updated.updated_by, self.other_user)
        self.assertEqual(services.bucket_balance(self.bucket), Decimal("0.00"))
        self.assertEqual(services.bucket_balance(self.other_bucket), Decimal("-40.00"))

        services.delete_external_entry(updated)
        self.assertEqual(LedgerEntry.objects.count(), 0)
        self.assertEqual(services.system_total(), Decimal("0.00"))

    def test_validation_rejects_bad_amount_label_and_date(self):
        for bad_amount in (Decimal("0.00"), Decimal("1.001"), Decimal("NaN"), 10.0):
            with self.subTest(amount=bad_amount):
                with self.assertRaises(ValidationError):
                    services.record_external_entry(
                        bucket=self.bucket,
                        amount=bad_amount,
                        label="Test",
                    )

        with self.assertRaises(ValidationError):
            services.record_external_entry(
                bucket=self.bucket,
                amount=Decimal("10.00"),
                label="   ",
            )

        with self.assertRaises(ValidationError):
            services.record_external_entry(
                bucket=self.bucket,
                amount=Decimal("10.00"),
                label="Bad date",
                date=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
            )

        self.assertEqual(LedgerEntry.objects.count(), 0)

    def test_transfer_leg_cannot_be_updated_or_deleted_as_external(self):
        src, _ = services.transfer_between_buckets(
            source=self.bucket,
            destination=self.other_bucket,
            amount=Decimal("10.00"),
        )

        with self.assertRaises(ValidationError):
            services.update_external_entry(src, amount=Decimal("-5.00"))
        with self.assertRaises(ValidationError):
            services.delete_external_entry(src)

        self.assertEqual(LedgerEntry.objects.count(), 2)


class TransferTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="alice", password="pw")
        self.editor = get_user_model().objects.create_user(username="bob", password="pw")
        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.income_bucket = services.create_bucket(bank_account=self.checking, name="Income")
        self.groceries = services.create_bucket(bank_account=self.checking, name="Groceries")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")
        services.record_external_entry(
            bucket=self.income_bucket,
            amount=Decimal("100.00"),
            label="Salary",
            actor=self.user,
        )

    def test_same_account_transfer_preserves_account_and_system_totals(self):
        src, dst = services.transfer_between_buckets(
            source=self.income_bucket,
            destination=self.groceries,
            amount=Decimal("40.00"),
            date=date(2026, 12, 5),
            note="Monthly budget",
            actor=self.user,
        )

        self.assertEqual(src.transfer_group, dst.transfer_group)
        self.assertEqual(src.amount, Decimal("-40.00"))
        self.assertEqual(dst.amount, Decimal("40.00"))
        self.assertEqual(src.label, "")
        self.assertEqual(dst.label, "")
        self.assertEqual(src.created_by, self.user)
        self.assertEqual(services.bucket_balance(self.income_bucket), Decimal("60.00"))
        self.assertEqual(services.bucket_balance(self.groceries), Decimal("40.00"))
        self.assertEqual(services.account_calculated_balance(self.checking), Decimal("100.00"))
        self.assertEqual(services.system_total(), Decimal("100.00"))

    def test_cross_account_transfer_moves_account_balances_and_preserves_system_total(self):
        services.transfer_between_buckets(
            source=self.income_bucket,
            destination=self.reserve,
            amount=Decimal("30.00"),
        )

        self.assertEqual(services.account_calculated_balance(self.checking), Decimal("70.00"))
        self.assertEqual(services.account_calculated_balance(self.savings), Decimal("30.00"))
        self.assertEqual(services.system_total(), Decimal("100.00"))

    def test_transfer_allows_negative_source_balance(self):
        services.transfer_between_buckets(
            source=self.income_bucket,
            destination=self.reserve,
            amount=Decimal("150.00"),
        )

        self.assertEqual(services.bucket_balance(self.income_bucket), Decimal("-50.00"))
        self.assertEqual(services.account_calculated_balance(self.checking), Decimal("-50.00"))
        self.assertEqual(services.account_calculated_balance(self.savings), Decimal("150.00"))
        self.assertEqual(services.system_total(), Decimal("100.00"))

    def test_transfer_failure_on_second_leg_rolls_back_first_leg(self):
        original_create = LedgerEntry.objects.create
        calls = 0

        def fail_second(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("boom")
            return original_create(**kwargs)

        with patch.object(LedgerEntry.objects, "create", side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                services.transfer_between_buckets(
                    source=self.income_bucket,
                    destination=self.groceries,
                    amount=Decimal("25.00"),
                )

        self.assertEqual(LedgerEntry.objects.count(), 1)
        self.assertEqual(services.system_total(), Decimal("100.00"))

    def test_update_transfer_updates_both_legs_atomically(self):
        src, dst = services.transfer_between_buckets(
            source=self.income_bucket,
            destination=self.groceries,
            amount=Decimal("40.00"),
            date=date(2026, 12, 5),
            note="Initial",
            actor=self.user,
        )
        group = src.transfer_group

        new_src, new_dst = services.update_transfer(
            group,
            destination=self.reserve,
            amount=Decimal("55.00"),
            date=date(2026, 12, 6),
            note="Adjusted",
            actor=self.editor,
        )

        self.assertEqual(new_src.amount, Decimal("-55.00"))
        self.assertEqual(new_dst.amount, Decimal("55.00"))
        self.assertEqual(new_dst.bucket, self.reserve)
        self.assertEqual(new_src.date, date(2026, 12, 6))
        self.assertEqual(new_dst.note, "Adjusted")
        self.assertEqual(new_src.updated_by, self.editor)
        self.assertEqual(new_dst.updated_by, self.editor)
        self.assertEqual(services.bucket_balance(self.groceries), Decimal("0.00"))
        self.assertEqual(services.account_calculated_balance(self.checking), Decimal("45.00"))
        self.assertEqual(services.account_calculated_balance(self.savings), Decimal("55.00"))
        self.assertEqual(services.system_total(), Decimal("100.00"))

    def test_update_transfer_failure_on_second_save_rolls_back(self):
        src, _ = services.transfer_between_buckets(
            source=self.income_bucket,
            destination=self.groceries,
            amount=Decimal("40.00"),
        )
        group = src.transfer_group
        original_save = LedgerEntry.save
        calls = 0

        def fail_second(self_entry, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("save failed")
            return original_save(self_entry, *args, **kwargs)

        with patch.object(LedgerEntry, "save", new=fail_second):
            with self.assertRaises(RuntimeError):
                services.update_transfer(group, amount=Decimal("60.00"))

        legs = list(LedgerEntry.objects.filter(transfer_group=group).order_by("amount"))
        self.assertEqual(legs[0].amount, Decimal("-40.00"))
        self.assertEqual(legs[1].amount, Decimal("40.00"))

    def test_delete_transfer_removes_both_legs_atomically(self):
        src, _ = services.transfer_between_buckets(
            source=self.income_bucket,
            destination=self.reserve,
            amount=Decimal("20.00"),
        )
        services.delete_transfer(src.transfer_group)

        self.assertEqual(LedgerEntry.objects.filter(transfer_group=src.transfer_group).count(), 0)
        self.assertEqual(services.account_calculated_balance(self.checking), Decimal("100.00"))
        self.assertEqual(services.account_calculated_balance(self.savings), Decimal("0.00"))

    def test_transfer_validation_rejects_invalid_requests(self):
        with self.assertRaises(ValidationError):
            services.transfer_between_buckets(
                source=self.income_bucket,
                destination=self.income_bucket,
                amount=Decimal("10.00"),
            )
        with self.assertRaises(ValidationError):
            services.transfer_between_buckets(
                source=self.income_bucket,
                destination=self.groceries,
                amount=Decimal("-10.00"),
            )
        with self.assertRaises(ValidationError):
            services.transfer_between_buckets(
                source=self.income_bucket,
                destination=self.groceries,
                amount=Decimal("10.005"),
            )
        usd_account = BankAccount(name="USD", currency="USD")
        usd_bucket = Bucket(name="Cash", bank_account=usd_account)
        with self.assertRaises(ValidationError) as raised:
            services.transfer_between_buckets(
                source=self.income_bucket,
                destination=usd_bucket,
                amount=Decimal("10.00"),
            )
        self.assertIn("currency", raised.exception.message_dict)
