from datetime import date
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from ledger import selectors, services


class SelectorReadModelTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="alice", password="pw")
        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.empty_account = services.create_account(name="Empty")
        self.snap_only_account = services.create_account(name="SnapOnly")
        services.record_bank_balance_snapshot(
            account=self.snap_only_account,
            actual_balance=Decimal("0.00"),
            actor=self.user,
        )

        self.main = services.create_bucket(bank_account=self.checking, name="Main")
        self.groceries = services.create_bucket(bank_account=self.checking, name="Groceries")
        self.old_bucket = services.create_bucket(bank_account=self.checking, name="Old")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")
        self.empty_bucket = services.create_bucket(bank_account=self.empty_account, name="Spare")

        services.record_external_entry(
            bucket=self.main,
            amount=Decimal("100.00"),
            label="Salary",
            date=date(2026, 12, 1),
            actor=self.user,
        )
        services.record_external_entry(
            bucket=self.old_bucket,
            amount=Decimal("20.00"),
            label="Legacy",
            date=date(2026, 12, 1),
            actor=self.user,
        )
        services.archive_bucket(self.old_bucket)

        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-55.00"),
            label="Supermarket",
            date=date(2026, 12, 3),
            actor=self.user,
        )
        self.same_src, _ = services.transfer_between_buckets(
            source=self.main,
            destination=self.groceries,
            amount=Decimal("40.00"),
            date=date(2026, 12, 4),
            note="Fund groceries",
            actor=self.user,
        )
        self.cross_src, self.cross_dst = services.transfer_between_buckets(
            source=self.main,
            destination=self.reserve,
            amount=Decimal("25.00"),
            date=date(2026, 12, 5),
            note="Save",
            actor=self.user,
        )

    def test_can_delete_account_and_bucket(self):
        self.assertTrue(selectors.can_delete_account(self.empty_account))
        self.assertFalse(selectors.can_delete_account(self.checking))
        self.assertFalse(selectors.can_delete_account(self.snap_only_account))
        self.assertTrue(selectors.can_delete_bucket(self.empty_bucket))
        self.assertFalse(selectors.can_delete_bucket(self.main))

    def test_dashboard_read_model_includes_archived_buckets_and_negative_warnings(self):
        services.archive_account(self.empty_account)
        model = selectors.dashboard_read_model()

        self.assertEqual(model["currency"], "EUR")
        self.assertEqual(model["system_total"], Decimal("65.00"))
        self.assertEqual(
            [a["name"] for a in model["active_accounts"]],
            ["Checking", "Savings", "SnapOnly"],
        )
        self.assertEqual(
            [a["name"] for a in model["archived_accounts"]],
            ["Empty"],
        )

        checking_model = model["active_accounts"][0]
        # Main (100 - 40 - 25 = 35) + Groceries (-55 + 40 = -15) + Old archived (20) = 40
        self.assertEqual(checking_model["calculated_balance"], Decimal("40.00"))
        self.assertFalse(checking_model["can_delete"])
        self.assertEqual([b["name"] for b in checking_model["active_buckets"]], ["Groceries", "Main"])
        self.assertEqual([b["name"] for b in checking_model["archived_buckets"]], ["Old"])
        self.assertTrue(model["has_negative_balances"])
        self.assertTrue(any("Groceries" in w for w in model["negative_warnings"]))

        groceries_model = checking_model["active_buckets"][0]
        self.assertEqual(groceries_model["balance"], Decimal("-15.00"))
        self.assertTrue(groceries_model["warnings"])

    def test_account_history_collapses_same_account_and_shows_cross_account_in_both(self):
        checking_rows = selectors.account_history_rows(self.checking)
        savings_rows = selectors.account_history_rows(self.savings)

        # Checking newest first: cross-account transfer (12/5), collapsed same-account transfer (12/4),
        # supermarket (12/3), then two 12/1 entries.
        self.assertEqual(len(checking_rows), 5)
        self.assertTrue(checking_rows[0]["is_transfer"])
        self.assertTrue(checking_rows[0]["is_cross_account"])
        self.assertEqual(checking_rows[0]["amount"], Decimal("-25.00"))
        self.assertEqual(checking_rows[0]["source_bucket"], self.main)
        self.assertEqual(checking_rows[0]["destination_bucket"], self.reserve)
        self.assertEqual(checking_rows[0]["counterpart_account"], self.savings)

        self.assertTrue(checking_rows[1]["is_transfer"])
        self.assertFalse(checking_rows[1]["is_cross_account"])
        self.assertEqual(checking_rows[1]["amount"], Decimal("0.00"))
        self.assertEqual(checking_rows[1]["transfer_amount"], Decimal("40.00"))
        self.assertEqual(checking_rows[1]["source_bucket"], self.main)
        self.assertEqual(checking_rows[1]["destination_bucket"], self.groceries)

        # Savings shows the incoming leg of the cross-account transfer with clear counterpart.
        self.assertEqual(len(savings_rows), 1)
        self.assertTrue(savings_rows[0]["is_transfer"])
        self.assertTrue(savings_rows[0]["is_cross_account"])
        self.assertEqual(savings_rows[0]["amount"], Decimal("25.00"))
        self.assertEqual(savings_rows[0]["source_bucket"], self.main)
        self.assertEqual(savings_rows[0]["destination_bucket"], self.reserve)
        self.assertEqual(savings_rows[0]["counterpart_account"], self.checking)

    def test_bucket_history_rows_include_counterpart_details(self):
        rows = selectors.bucket_history_rows(self.groceries)
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["is_transfer"])
        self.assertFalse(rows[0]["is_cross_account"])
        self.assertEqual(rows[0]["amount"], Decimal("40.00"))
        self.assertEqual(rows[0]["counterpart_bucket"], self.main)
        self.assertFalse(rows[1]["is_transfer"])
        self.assertEqual(rows[1]["label"], "Supermarket")

    def test_transfer_read_model_returns_both_legs_and_rejects_invalid(self):
        model = selectors.transfer_read_model(self.cross_src.transfer_group)
        self.assertEqual(model["source_bucket"], self.main)
        self.assertEqual(model["destination_bucket"], self.reserve)
        self.assertEqual(model["amount"], Decimal("25.00"))
        self.assertEqual(model["note"], "Save")
        self.assertEqual(model["created_by"], self.user)

        with self.assertRaises(ValidationError):
            selectors.transfer_read_model("not-a-uuid")
        with self.assertRaises(ValidationError):
            selectors.transfer_read_model(uuid4())
