from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from ledger import selectors, services
from ledger.invariants import find_invariant_violations
from ledger.models import ActualBankBalanceSnapshot, BankAccount, Bucket, LedgerEntry


class BalanceAndSnapshotTests(TestCase):
    def test_account_calculated_balance_includes_archived_buckets(self):
        account = services.create_account(name="Everyday")
        main = services.create_bucket(bank_account=account, name="Main")
        old_bucket = services.create_bucket(bank_account=account, name="Groceries")
        services.record_external_entry(
            bucket=main,
            amount=Decimal("100.00"),
            label="Income",
        )
        services.record_external_entry(
            bucket=old_bucket,
            amount=Decimal("-30.00"),
            label="Market",
        )
        services.archive_bucket(old_bucket)

        self.assertEqual(services.bucket_balance(old_bucket), Decimal("-30.00"))
        self.assertEqual(services.account_calculated_balance(account), Decimal("70.00"))
        self.assertEqual(services.system_total(currency="EUR"), Decimal("70.00"))

        model = services.account_read_model(account)
        self.assertTrue(
            any(b["id"] == old_bucket.pk and b["archived"] for b in model["buckets"])
        )
        self.assertEqual(old_bucket.entries.count(), 1)

    def test_negative_balances_are_allowed_and_have_clear_warnings(self):
        account = services.create_account(name="Everyday")
        bucket = services.create_bucket(bank_account=account, name="Groceries")
        services.record_external_entry(
            bucket=bucket,
            amount=Decimal("-30.00"),
            label="Market",
        )

        bucket_model = services.bucket_read_model(bucket)
        account_model = services.account_read_model(account)

        self.assertEqual(bucket_model["balance"], Decimal("-30.00"))
        self.assertEqual(account_model["calculated_balance"], Decimal("-30.00"))
        self.assertTrue(
            any("overspending" in w.lower() for w in bucket_model["warnings"])
        )
        self.assertTrue(
            any("overdraft" in w.lower() for w in account_model["warnings"])
        )
        self.assertEqual(account_model["currency"], "EUR")

    def test_calculated_balance_matches_sum_of_buckets_across_accounts(self):
        first = services.create_account(name="Checking")
        second = services.create_account(name="Savings")
        b1 = services.create_bucket(bank_account=first, name="Income")
        b2 = services.create_bucket(bank_account=first, name="Food")
        b3 = services.create_bucket(bank_account=second, name="Reserve")

        services.record_external_entry(bucket=b1, amount=Decimal("100.00"), label="Salary")
        services.record_external_entry(bucket=b2, amount=Decimal("-30.00"), label="Groceries")
        services.record_external_entry(bucket=b3, amount=Decimal("20.00"), label="Bonus")
        services.archive_bucket(b2)

        self.assertEqual(services.account_calculated_balance(first), Decimal("70.00"))
        self.assertEqual(services.account_calculated_balance(second), Decimal("20.00"))
        self.assertEqual(services.system_total(), Decimal("90.00"))

    def test_snapshot_does_not_mutate_calculated_balance_and_exposes_gap(self):
        user = get_user_model().objects.create_user(username="alice", password="pw")
        account = services.create_account(name="Everyday")
        bucket = services.create_bucket(bank_account=account, name="Main")
        services.record_external_entry(bucket=bucket, amount=Decimal("100.00"), label="Salary")

        model_before = services.account_read_model(account)
        self.assertIsNone(model_before["actual_balance"])
        self.assertIsNone(model_before["gap"])

        snapshot = services.record_bank_balance_snapshot(
            account=account,
            actual_balance=Decimal("95.00"),
            note="Bank app check",
            actor=user,
        )

        self.assertEqual(snapshot.actual_balance, Decimal("95.00"))
        self.assertEqual(snapshot.note, "Bank app check")
        self.assertEqual(snapshot.created_by, user)
        self.assertEqual(services.account_calculated_balance(account), Decimal("100.00"))
        self.assertEqual(services.system_total(), Decimal("100.00"))

        model_after = services.account_read_model(account)
        self.assertEqual(model_after["actual_balance"], Decimal("95.00"))
        self.assertEqual(model_after["calculated_balance"], Decimal("100.00"))
        self.assertEqual(model_after["gap"], Decimal("-5.00"))

    def test_snapshot_rollback_restores_previous_latest_and_gap(self):
        account = services.create_account(name="Everyday")
        bucket = services.create_bucket(bank_account=account, name="Main")
        services.record_external_entry(bucket=bucket, amount=Decimal("100.00"), label="Salary")

        t1 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
        services.record_bank_balance_snapshot(
            account=account, actual_balance=Decimal("100.00"), taken_at=t1
        )
        bad = services.record_bank_balance_snapshot(
            account=account, actual_balance=Decimal("999.00"), taken_at=t2
        )

        self.assertEqual(services.account_read_model(account)["gap"], Decimal("899.00"))

        services.delete_bank_balance_snapshot(bad)
        model = services.account_read_model(account)
        self.assertEqual(model["actual_balance"], Decimal("100.00"))
        self.assertEqual(model["gap"], Decimal("0.00"))

    def test_snapshot_timestamps_are_aware_and_stored_in_utc(self):
        account = services.create_account(name="Everyday")
        naive = datetime(2026, 1, 1, 12, 0)
        with self.assertRaises(ValidationError):
            services.record_bank_balance_snapshot(
                account=account,
                actual_balance=Decimal("95.00"),
                taken_at=naive,
            )

        offset = timezone(timedelta(hours=2))
        snapshot = services.record_bank_balance_snapshot(
            account=account,
            actual_balance=Decimal("95.00"),
            taken_at=datetime(2026, 1, 1, 12, 0, tzinfo=offset),
        )
        self.assertEqual(snapshot.taken_at.utcoffset(), timedelta(0))
        self.assertEqual(
            snapshot.taken_at,
            datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
        )

    def test_selectors_and_snapshots_reject_unsupported_currency_and_unsaved_account(self):
        with self.assertRaises(ValidationError) as raised:
            services.system_total(currency="USD")
        self.assertIn("currency", raised.exception.message_dict)

        account = services.create_account(name="Everyday")
        with self.assertRaises(ValidationError) as raised:
            services.record_bank_balance_snapshot(
                account=account,
                actual_balance=Decimal("95.00"),
                currency="",
            )
        self.assertIn("currency", raised.exception.message_dict)

        unsaved = BankAccount(name="Unsaved", currency="EUR")
        with self.assertRaises(ValidationError) as raised:
            services.record_bank_balance_snapshot(
                account=unsaved,
                actual_balance=Decimal("95.00"),
            )
        self.assertIn("account", raised.exception.message_dict)

    def test_book_balance_gap_adjustment_positive_and_negative_gaps(self):
        user = get_user_model().objects.create_user(username="alice", password="pw")
        account = services.create_account(name="Checking")
        main = services.create_bucket(bank_account=account, name="Main")
        food = services.create_bucket(bank_account=account, name="Food")
        old_bucket = services.create_bucket(bank_account=account, name="Old")

        services.record_external_entry(
            bucket=main, amount=Decimal("100.00"), label="Salary", actor=user
        )
        services.record_external_entry(
            bucket=old_bucket, amount=Decimal("20.00"), label="Legacy", actor=user
        )
        services.archive_bucket(old_bucket)
        # Calculated balance is 120.00 (includes archived bucket).
        services.record_bank_balance_snapshot(
            account=account, actual_balance=Decimal("135.50"), actor=user
        )

        # Positive gap (+15.50).
        adj_pos = services.book_balance_gap_adjustment(
            account=account,
            bucket=main,
            expected_gap=Decimal("15.50"),
            actor=user,
        )
        self.assertEqual(adj_pos.amount, Decimal("15.50"))
        self.assertEqual(adj_pos.label, "Balance adjustment")
        self.assertEqual(adj_pos.created_by, user)
        self.assertEqual(adj_pos.bucket, main)
        self.assertEqual(services.account_calculated_balance(account), Decimal("135.50"))
        self.assertEqual(services.system_total(), Decimal("135.50"))
        self.assertEqual(services.account_read_model(account)["gap"], Decimal("0.00"))

        # Negative gap (-25.00) making the chosen bucket negative (allowed).
        services.record_bank_balance_snapshot(
            account=account, actual_balance=Decimal("110.50"), actor=user
        )
        adj_neg = services.book_balance_gap_adjustment(
            account=account,
            bucket=food,
            label="Bank fee reconciliation",
            date=date(2026, 12, 20),
            note="Monthly check",
            expected_gap=Decimal("-25.00"),
            actor=user,
        )
        self.assertEqual(adj_neg.amount, Decimal("-25.00"))
        self.assertEqual(adj_neg.label, "Bank fee reconciliation")
        self.assertEqual(adj_neg.date, date(2026, 12, 20))
        self.assertEqual(adj_neg.note, "Monthly check")
        self.assertEqual(services.bucket_balance(food), Decimal("-25.00"))
        self.assertEqual(services.account_calculated_balance(account), Decimal("110.50"))
        self.assertEqual(services.system_total(), Decimal("110.50"))
        self.assertEqual(services.account_read_model(account)["gap"], Decimal("0.00"))
        self.assertEqual(find_invariant_violations(), [])

    def test_book_balance_gap_adjustment_validation_and_idempotency_guard(self):
        account = services.create_account(name="Checking")
        other_account = services.create_account(name="Savings")
        main = services.create_bucket(bank_account=account, name="Main")
        other_bucket = services.create_bucket(bank_account=other_account, name="Reserve")
        services.record_external_entry(bucket=main, amount=Decimal("100.00"), label="Salary")

        # No snapshot yet.
        with self.assertRaises(ValidationError) as raised:
            services.book_balance_gap_adjustment(account=account, bucket=main)
        self.assertIn("account", raised.exception.message_dict)

        # Unsaved account / bucket rejected.
        with self.assertRaises(ValidationError) as raised:
            services.book_balance_gap_adjustment(
                account=BankAccount(name="Unsaved", currency="EUR"),
                bucket=main,
            )
        self.assertIn("account", raised.exception.message_dict)

        with self.assertRaises(ValidationError) as raised:
            services.book_balance_gap_adjustment(
                account=account,
                bucket=Bucket(bank_account=account, name="Unsaved"),
            )
        self.assertIn("bucket", raised.exception.message_dict)

        # Zero gap rejected.
        services.record_bank_balance_snapshot(
            account=account, actual_balance=Decimal("100.00")
        )
        with self.assertRaises(ValidationError) as raised:
            services.book_balance_gap_adjustment(account=account, bucket=main)
        self.assertIn("account", raised.exception.message_dict)

        # Nonzero gap for remaining guards.
        services.record_bank_balance_snapshot(
            account=account, actual_balance=Decimal("90.00")
        )

        # Bucket from another account rejected.
        with self.assertRaises(ValidationError) as raised:
            services.book_balance_gap_adjustment(account=account, bucket=other_bucket)
        self.assertIn("bucket", raised.exception.message_dict)

        # Invalid expected_gap (float / >2 decimals).
        with self.assertRaises(ValidationError) as raised:
            services.book_balance_gap_adjustment(
                account=account, bucket=main, expected_gap=-10.0
            )
        self.assertIn("expected_gap", raised.exception.message_dict)

        with self.assertRaises(ValidationError) as raised:
            services.book_balance_gap_adjustment(
                account=account, bucket=main, expected_gap=Decimal("-10.001")
            )
        self.assertIn("expected_gap", raised.exception.message_dict)

        # Stale expected_gap rejected.
        with self.assertRaises(ValidationError) as raised:
            services.book_balance_gap_adjustment(
                account=account, bucket=main, expected_gap=Decimal("-5.00")
            )
        self.assertIn("expected_gap", raised.exception.message_dict)

        # Valid booking succeeds, second identical call fails (gap is now 0).
        services.book_balance_gap_adjustment(
            account=account, bucket=main, expected_gap=Decimal("-10.00")
        )
        with self.assertRaises(ValidationError):
            services.book_balance_gap_adjustment(
                account=account, bucket=main, expected_gap=Decimal("-10.00")
            )
        self.assertEqual(LedgerEntry.objects.count(), 2)
        self.assertEqual(find_invariant_violations(), [])

    def test_revert_to_bank_balance_snapshot_creates_new_utc_snapshot_without_ledger_mutation(self):
        user = get_user_model().objects.create_user(username="alice", password="pw")
        account = services.create_account(name="Checking")
        bucket = services.create_bucket(bank_account=account, name="Main")
        services.record_external_entry(bucket=bucket, amount=Decimal("100.00"), label="Salary")

        t1 = datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)
        t2 = datetime(2026, 12, 2, 11, 0, tzinfo=timezone.utc)
        s1 = services.record_bank_balance_snapshot(
            account=account, actual_balance=Decimal("98.50"), taken_at=t1, note="Initial", actor=user
        )
        services.record_bank_balance_snapshot(
            account=account, actual_balance=Decimal("500.00"), taken_at=t2, note="Typo", actor=user
        )

        reverted = services.revert_to_bank_balance_snapshot(s1, actor=user)
        self.assertNotEqual(reverted.pk, s1.pk)
        self.assertEqual(reverted.actual_balance, Decimal("98.50"))
        self.assertEqual(reverted.currency, "EUR")
        self.assertEqual(reverted.created_by, user)
        self.assertEqual(reverted.taken_at.utcoffset(), timedelta(0))
        self.assertIn("2026-12-01 09:30 UTC", reverted.note)
        self.assertEqual(services.account_calculated_balance(account), Decimal("100.00"))
        self.assertEqual(services.system_total(), Decimal("100.00"))
        self.assertEqual(services.account_read_model(account)["actual_balance"], Decimal("98.50"))
        self.assertEqual(services.account_read_model(account)["gap"], Decimal("-1.50"))
        self.assertEqual(LedgerEntry.objects.count(), 1)

        custom = services.revert_to_bank_balance_snapshot(s1, note="Custom revert note", actor=user)
        self.assertEqual(custom.note, "Custom revert note")

        unsaved = ActualBankBalanceSnapshot(
            bank_account=account, actual_balance=Decimal("10.00"), currency="EUR"
        )
        with self.assertRaises(ValidationError) as raised:
            services.revert_to_bank_balance_snapshot(unsaved)
        self.assertIn("snapshot", raised.exception.message_dict)

    def test_zero_balance_avoids_sqlite_float_sum_drift(self):
        account = services.create_account(name="Trade Republic")
        salary = services.create_bucket(bank_account=account, name="Salary")
        housing = services.create_bucket(bank_account=account, name="Housing")

        # Housing gets +1153.57, -1100.00, -53.57 => exact 0.00 (SQLite float SUM gives -6.39e-14).
        services.record_external_entry(
            bucket=salary, amount=Decimal("1153.57"), label="Paycheck"
        )
        services.transfer_between_buckets(
            source=salary,
            destination=housing,
            amount=Decimal("1153.57"),
            note="initial adjustment",
        )
        services.transfer_between_buckets(
            source=housing,
            destination=salary,
            amount=Decimal("1100.00"),
            note="rebalance",
        )
        services.record_external_entry(
            bucket=housing, amount=Decimal("-53.57"), label="Utilities"
        )
        services.record_external_entry(
            bucket=salary, amount=Decimal("-1100.00"), label="Rent"
        )

        # Classic IEEE-754 cancellation: +0.10 + +0.20 - 0.30 == 0.00.
        other_account = services.create_account(name="Pocket")
        other_bucket = services.create_bucket(bank_account=other_account, name="Cash")
        services.record_external_entry(
            bucket=other_bucket, amount=Decimal("0.10"), label="Coin 1"
        )
        services.record_external_entry(
            bucket=other_bucket, amount=Decimal("0.20"), label="Coin 2"
        )
        services.record_external_entry(
            bucket=other_bucket, amount=Decimal("-0.30"), label="Snack"
        )

        for value in (
            services.bucket_balance(housing),
            services.bucket_balance(salary),
            services.bucket_balance(other_bucket),
            services.account_calculated_balance(account),
            services.account_calculated_balance(other_account),
            services.system_total(currency="EUR"),
        ):
            self.assertEqual(value, Decimal("0.00"))
            self.assertEqual(str(value), "0.00")
            self.assertFalse(value < 0)
            self.assertFalse(value.is_signed())

        housing_model = services.bucket_read_model(housing)
        self.assertEqual(housing_model["balance"], Decimal("0.00"))
        self.assertEqual(str(housing_model["balance"]), "0.00")
        self.assertFalse(housing_model["balance"].is_signed())
        self.assertEqual(housing_model["warnings"], [])

        services.record_bank_balance_snapshot(
            account=account, actual_balance=Decimal("0.00")
        )
        account_model = services.account_read_model(account)
        self.assertEqual(account_model["calculated_balance"], Decimal("0.00"))
        self.assertEqual(str(account_model["calculated_balance"]), "0.00")
        self.assertFalse(account_model["calculated_balance"].is_signed())
        self.assertEqual(account_model["gap"], Decimal("0.00"))
        self.assertEqual(account_model["warnings"], [])
        with self.assertRaises(ValidationError):
            services.book_balance_gap_adjustment(account=account, bucket=housing)

        dashboard = selectors.dashboard_read_model(currency="EUR")
        self.assertEqual(dashboard["system_total"], Decimal("0.00"))
        self.assertEqual(str(dashboard["system_total"]), "0.00")
        self.assertFalse(dashboard["system_total"].is_signed())
        self.assertFalse(dashboard["has_negative_balances"])
        self.assertEqual(dashboard["negative_warnings"], [])
        for acct_item in dashboard["active_accounts"]:
            self.assertEqual(acct_item["calculated_balance"], Decimal("0.00"))
            self.assertEqual(str(acct_item["calculated_balance"]), "0.00")
            self.assertFalse(acct_item["calculated_balance"].is_signed())
            self.assertEqual(acct_item["warnings"], [])
            for b_item in acct_item["active_buckets"]:
                self.assertEqual(b_item["balance"], Decimal("0.00"))
                self.assertEqual(str(b_item["balance"]), "0.00")
                self.assertFalse(b_item["balance"].is_signed())
                self.assertEqual(b_item["warnings"], [])

        services.archive_bucket(housing)
        services.archive_account(account)
        archive = selectors.archive_read_model(currency="EUR")
        archived_acct = next(
            a for a in archive["archived_accounts"] if a["id"] == account.pk
        )
        archived_bucket = next(
            b for b in archive["archived_buckets"] if b["id"] == housing.pk
        )
        self.assertEqual(archived_acct["calculated_balance"], Decimal("0.00"))
        self.assertEqual(str(archived_acct["calculated_balance"]), "0.00")
        self.assertFalse(archived_acct["calculated_balance"].is_signed())
        self.assertEqual(archived_acct["warnings"], [])
        self.assertEqual(archived_acct["entry_count"], 7)

        self.assertEqual(archived_bucket["balance"], Decimal("0.00"))
        self.assertEqual(str(archived_bucket["balance"]), "0.00")
        self.assertFalse(archived_bucket["balance"].is_signed())
        self.assertEqual(archived_bucket["warnings"], [])
        self.assertEqual(archived_bucket["entry_count"], 3)
