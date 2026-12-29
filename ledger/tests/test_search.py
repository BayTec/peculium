from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from ledger import insights, selectors, services

User = get_user_model()


class SearchLedgerEntriesTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user(username="alice", password="pw")
        self.bob = User.objects.create_user(username="bob", password="pw")
        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.old_acct = services.create_account(name="Old Bank")

        self.income = services.create_bucket(bank_account=self.checking, name="Income")
        self.groceries = services.create_bucket(bank_account=self.checking, name="Groceries")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")
        self.old_bucket = services.create_bucket(bank_account=self.old_acct, name="ArchiveBucket")

        self.e_salary = services.record_external_entry(
            bucket=self.income,
            amount=Decimal("2500.00"),
            label="Salary",
            note="Monthly payroll",
            date=date(2026, 12, 1),
            actor=self.alice,
        )
        self.e_food = services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-85.40"),
            label="REWE",
            note="Weekly groceries",
            date=date(2026, 12, 5),
            actor=self.bob,
        )
        self.e_old = services.record_external_entry(
            bucket=self.old_bucket,
            amount=Decimal("-30.00"),
            label="Legacy Fee",
            date=date(2026, 11, 15),
            actor=self.alice,
        )
        self.t_same = services.transfer_between_buckets(
            source=self.income,
            destination=self.groceries,
            amount=Decimal("300.00"),
            note="Monthly food budget",
            date=date(2026, 12, 2),
            actor=self.alice,
        )
        self.t_cross = services.transfer_between_buckets(
            source=self.income,
            destination=self.reserve,
            amount=Decimal("500.00"),
            note="Emergency fund",
            date=date(2026, 12, 3),
            actor=self.bob,
        )
        services.archive_bucket(self.old_bucket)
        services.archive_account(self.old_acct)

    def test_global_search_deduplicates_transfers_and_computes_external_summary(self):
        res = insights.search_ledger_entries()
        self.assertEqual(res["summary"]["total_count"], 5)
        self.assertEqual(res["summary"]["external_count"], 3)
        self.assertEqual(res["summary"]["transfer_count"], 2)
        self.assertEqual(res["summary"]["external_income"], Decimal("2500.00"))
        self.assertEqual(res["summary"]["external_spending"], Decimal("115.40"))
        self.assertEqual(res["summary"]["net_external"], Decimal("2384.60"))

        transfer_rows = [r for r in res["rows"] if r["is_transfer"]]
        self.assertEqual(len(transfer_rows), 2)
        for row in transfer_rows:
            self.assertEqual(row["amount_mode"], "magnitude")
            self.assertEqual(row["display_amount"], row["transfer_amount"])

    def test_account_and_bucket_filters_set_correct_transfer_display_amount(self):
        # Cross-account viewed from source account -> -500, same-account -> 0.00
        chk_res = insights.search_ledger_entries(account=self.checking, entry_type="transfer")
        self.assertEqual(chk_res["summary"]["transfer_count"], 2)
        by_group = {r["transfer_group"]: r for r in chk_res["rows"]}
        self.assertEqual(by_group[self.t_cross[0].transfer_group]["display_amount"], Decimal("-500.00"))
        self.assertEqual(by_group[self.t_cross[0].transfer_group]["amount_mode"], "signed")
        self.assertEqual(by_group[self.t_same[0].transfer_group]["display_amount"], Decimal("0.00"))
        self.assertEqual(by_group[self.t_same[0].transfer_group]["amount_mode"], "zero")

        # Cross-account viewed from destination account -> +500 signed
        sav_res = insights.search_ledger_entries(account=self.savings, entry_type="transfer")
        self.assertEqual(sav_res["summary"]["transfer_count"], 1)
        self.assertEqual(sav_res["rows"][0]["display_amount"], Decimal("500.00"))
        self.assertEqual(sav_res["rows"][0]["amount_mode"], "signed")

        # Viewed from destination bucket -> +300 signed
        groc_res = insights.search_ledger_entries(bucket=self.groceries, entry_type="transfer")
        self.assertEqual(groc_res["summary"]["transfer_count"], 1)
        self.assertEqual(groc_res["rows"][0]["display_amount"], Decimal("300.00"))
        self.assertEqual(groc_res["rows"][0]["amount_mode"], "signed")

    def test_text_type_date_user_and_archive_filters(self):
        self.assertEqual(
            insights.search_ledger_entries(q="emergency")["summary"]["total_count"], 1
        )
        self.assertEqual(
            insights.search_ledger_entries(q="rewe")["summary"]["total_count"], 1
        )
        self.assertEqual(
            insights.search_ledger_entries(q="reserve")["summary"]["transfer_count"], 1
        )
        self.assertEqual(
            insights.search_ledger_entries(entry_type="expense")["summary"]["external_count"], 2
        )
        self.assertEqual(
            insights.search_ledger_entries(entry_type="income")["summary"]["external_count"], 1
        )
        self.assertEqual(
            insights.search_ledger_entries(entry_type="external")["summary"]["total_count"], 3
        )
        self.assertEqual(
            insights.search_ledger_entries(
                date_from=date(2026, 12, 1),
                date_to=date(2026, 12, 3),
            )["summary"]["total_count"],
            3,
        )
        self.assertEqual(
            insights.search_ledger_entries(user=self.bob)["summary"]["total_count"], 2
        )
        self.assertEqual(
            insights.search_ledger_entries(archive_scope="archived")["summary"]["total_count"], 1
        )
        self.assertEqual(
            insights.search_ledger_entries(archive_scope="active")["summary"]["total_count"], 4
        )

    def test_invalid_search_parameters_raise_validation_error(self):
        with self.assertRaises(ValidationError):
            insights.search_ledger_entries(entry_type="invalid")
        with self.assertRaises(ValidationError):
            insights.search_ledger_entries(archive_scope="invalid")
        with self.assertRaises(ValidationError):
            insights.search_ledger_entries(
                date_from=date(2026, 12, 10),
                date_to=date(2026, 12, 1),
            )
        with self.assertRaises(ValidationError):
            insights.search_ledger_entries(currency="GBP")


class ArchiveReadModelTests(TestCase):
    def test_archive_read_model_reports_balances_warnings_and_can_delete(self):
        active_acct = services.create_account(name="Active")
        empty_archived_bucket = services.create_bucket(bank_account=active_acct, name="EmptyArchived")
        services.archive_bucket(empty_archived_bucket)

        archived_acct = services.create_account(name="Old Checking")
        neg_bucket = services.create_bucket(bank_account=archived_acct, name="Old Negative")
        services.record_external_entry(
            bucket=neg_bucket,
            amount=Decimal("-25.00"),
            label="Fee",
            date=date(2026, 11, 1),
        )
        services.record_bank_balance_snapshot(
            account=archived_acct,
            actual_balance=Decimal("-20.00"),
        )
        services.archive_bucket(neg_bucket)
        services.archive_account(archived_acct)

        empty_archived_acct = services.create_account(name="Empty Old")
        services.archive_account(empty_archived_acct)

        model = selectors.archive_read_model(currency="EUR")
        self.assertEqual(model["total_archived_count"], 4)
        self.assertEqual(len(model["archived_accounts"]), 2)
        self.assertEqual(len(model["archived_buckets"]), 2)

        acct_by_name = {item["name"]: item for item in model["archived_accounts"]}
        self.assertTrue(acct_by_name["Empty Old"]["can_delete"])
        self.assertFalse(acct_by_name["Old Checking"]["can_delete"])
        self.assertEqual(acct_by_name["Old Checking"]["calculated_balance"], Decimal("-25.00"))
        self.assertEqual(acct_by_name["Old Checking"]["gap"], Decimal("5.00"))
        self.assertEqual(acct_by_name["Old Checking"]["entry_count"], 1)
        self.assertEqual(acct_by_name["Old Checking"]["bucket_count"], 1)
        self.assertTrue(acct_by_name["Old Checking"]["warnings"])

        bucket_by_name = {item["name"]: item for item in model["archived_buckets"]}
        self.assertTrue(bucket_by_name["EmptyArchived"]["can_delete"])
        self.assertFalse(bucket_by_name["Old Negative"]["can_delete"])
        self.assertTrue(bucket_by_name["Old Negative"]["account_archived"])
        self.assertTrue(bucket_by_name["Old Negative"]["warnings"])
