from datetime import datetime, timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from ledger import selectors, services
from ledger.invariants import find_invariant_violations
from ledger.models import ActualBankBalanceSnapshot, LedgerEntry
from web.models import complete_initial_setup

User = get_user_model()


class SnapshotAndReconciliationViewTests(TestCase):
    def setUp(self):
        self.admin = complete_initial_setup(username="admin", password="StrongPass!99")
        self.member = User.objects.create_user(username="member", password="StrongPass!99")
        self.client.force_login(self.admin)

        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.empty = services.create_account(name="Empty")
        self.main = services.create_bucket(bank_account=self.checking, name="Main")
        self.food = services.create_bucket(bank_account=self.checking, name="Food")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")

        services.record_external_entry(
            bucket=self.main,
            amount=Decimal("1000.00"),
            label="Salary",
            actor=self.admin,
        )

    def test_snapshot_and_adjustment_routes_require_login(self):
        snap = services.record_bank_balance_snapshot(
            account=self.checking, actual_balance=Decimal("1000.00"), actor=self.admin
        )
        self.client.logout()

        for url in (
            reverse("account_snapshots", args=[self.checking.pk]),
            reverse("account_snapshot_create", args=[self.checking.pk]),
        ):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302)
            self.assertIn(reverse("login"), resp["Location"])

        for url in (
            reverse("account_snapshot_delete", args=[self.checking.pk, snap.pk]),
            reverse("account_snapshot_revert", args=[self.checking.pk, snap.pk]),
            reverse("account_adjust_gap", args=[self.checking.pk]),
        ):
            resp = self.client.post(url)
            self.assertEqual(resp.status_code, 302)
            self.assertIn(reverse("login"), resp["Location"])

    def test_dashboard_and_account_detail_show_calculated_actual_and_gap(self):
        # Before any snapshot.
        dash = self.client.get(reverse("dashboard"))
        self.assertContains(dash, "Calculated")
        self.assertContains(dash, "Actual")
        self.assertContains(dash, "Gap")
        self.assertContains(dash, "No snapshot")

        detail = self.client.get(reverse("account_detail", args=[self.checking.pk]))
        self.assertContains(detail, "1.000,00€")
        self.assertContains(detail, "No snapshot recorded")

        # Matched snapshot (gap = 0).
        services.record_bank_balance_snapshot(
            account=self.checking,
            actual_balance=Decimal("1000.00"),
            actor=self.admin,
        )
        dash = self.client.get(reverse("dashboard"))
        self.assertContains(dash, "Matched")
        self.assertContains(dash, "0,00€")

        # Positive gap (+25,50) on checking, negative gap (-10,00) on savings.
        services.record_bank_balance_snapshot(
            account=self.checking,
            actual_balance=Decimal("1025.50"),
            actor=self.admin,
        )
        services.record_bank_balance_snapshot(
            account=self.savings,
            actual_balance=Decimal("-10.00"),
            actor=self.admin,
        )
        dash = self.client.get(reverse("dashboard"))
        self.assertContains(dash, "1.025,50€")
        self.assertContains(dash, "+25,50€")
        self.assertContains(dash, "-10,00€")

        detail = self.client.get(reverse("account_detail", args=[self.checking.pk]))
        self.assertContains(detail, "1.025,50€")
        self.assertContains(detail, "+25,50€")
        self.assertContains(detail, "Book Adjustment (+25,50€)")

    def test_create_snapshots_positive_zero_negative_and_never_mutate_ledger(self):
        # Positive with German format & custom UTC timestamp.
        resp = self.client.post(
            reverse("account_snapshot_create", args=[self.checking.pk]),
            {
                "actual_balance": "1.250,50",
                "taken_at": "2026-12-10T14:30",
                "note": "Banking app check",
            },
        )
        self.assertRedirects(resp, reverse("account_detail", args=[self.checking.pk]))

        # Zero balance with blank taken_at (defaults to now UTC).
        self.client.force_login(self.member)
        resp = self.client.post(
            reverse("account_snapshot_create", args=[self.checking.pk]),
            {
                "actual_balance": "0,00",
                "taken_at": "",
                "note": "Zero check",
            },
        )
        self.assertRedirects(resp, reverse("account_detail", args=[self.checking.pk]))

        # Negative overdraft balance.
        resp = self.client.post(
            reverse("account_snapshot_create", args=[self.checking.pk]),
            {
                "actual_balance": "-45,20",
                "taken_at": "",
                "note": "Overdraft check",
            },
        )
        self.assertRedirects(resp, reverse("account_detail", args=[self.checking.pk]))

        # Invalid amounts rejected cleanly.
        for bad in ("10.123", "abc", ""):
            with self.subTest(actual_balance=bad):
                resp = self.client.post(
                    reverse("account_snapshot_create", args=[self.checking.pk]),
                    {"actual_balance": bad, "taken_at": "", "note": ""},
                )
                self.assertEqual(resp.status_code, 200)

        self.assertEqual(ActualBankBalanceSnapshot.objects.count(), 3)
        self.assertEqual(LedgerEntry.objects.count(), 1)
        self.assertEqual(selectors.account_calculated_balance(self.checking), Decimal("1000.00"))
        self.assertEqual(selectors.system_total(), Decimal("1000.00"))

        first = ActualBankBalanceSnapshot.objects.get(note="Banking app check")
        self.assertEqual(first.actual_balance, Decimal("1250.50"))
        self.assertEqual(first.taken_at, datetime(2026, 12, 10, 14, 30, tzinfo=timezone.utc))
        self.assertEqual(first.created_by, self.admin)

        latest = selectors.account_latest_snapshot(self.checking)
        self.assertEqual(latest.actual_balance, Decimal("-45.20"))
        self.assertEqual(latest.created_by, self.member)
        self.assertEqual(find_invariant_violations(), [])

    def test_snapshot_history_rollback_revert_and_cross_account_isolation(self):
        t1 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
        s1 = services.record_bank_balance_snapshot(
            account=self.checking,
            actual_balance=Decimal("1000.00"),
            taken_at=t1,
            note="First check",
            actor=self.admin,
        )
        s2 = services.record_bank_balance_snapshot(
            account=self.checking,
            actual_balance=Decimal("1120.50"),
            taken_at=t2,
            note="Mistaken entry",
            actor=self.member,
        )

        # History view shows deltas, notes, users, and Initial label.
        history = self.client.get(reverse("account_snapshots", args=[self.checking.pk]))
        self.assertContains(history, "First check")
        self.assertContains(history, "Mistaken entry")
        self.assertContains(history, "+120,50€")
        self.assertContains(history, "Initial")
        self.assertContains(history, "Current")
        self.assertContains(history, "admin")
        self.assertContains(history, "member")

        # Cross-account isolation returns 404.
        self.assertEqual(
            self.client.post(
                reverse("account_snapshot_delete", args=[self.savings.pk, s2.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("account_snapshot_revert", args=[self.savings.pk, s1.pk])
            ).status_code,
            404,
        )

        # Revert to older snapshot creates a new current snapshot without mutating the ledger.
        resp = self.client.post(
            reverse("account_snapshot_revert", args=[self.checking.pk, s1.pk])
        )
        self.assertRedirects(resp, reverse("account_snapshots", args=[self.checking.pk]))
        self.assertEqual(ActualBankBalanceSnapshot.objects.filter(bank_account=self.checking).count(), 3)
        latest = selectors.account_latest_snapshot(self.checking)
        self.assertEqual(latest.actual_balance, Decimal("1000.00"))
        self.assertIn("2026-12-01 09:00 UTC", latest.note)
        self.assertEqual(LedgerEntry.objects.count(), 1)

        # Roll back latest and then the mistaken snapshot restores s1 as current.
        self.client.post(reverse("account_snapshot_delete", args=[self.checking.pk, latest.pk]))
        self.assertEqual(selectors.account_latest_snapshot(self.checking).pk, s2.pk)
        self.client.post(reverse("account_snapshot_delete", args=[self.checking.pk, s2.pk]))
        self.assertEqual(selectors.account_latest_snapshot(self.checking).pk, s1.pk)

        # Deleting all snapshots on an otherwise empty account makes it deletable again.
        empty_snap = services.record_bank_balance_snapshot(
            account=self.empty, actual_balance=Decimal("0.00"), actor=self.admin
        )
        self.assertFalse(selectors.can_delete_account(self.empty))
        self.client.post(
            reverse("account_snapshot_delete", args=[self.empty.pk, empty_snap.pk])
        )
        self.assertTrue(selectors.can_delete_account(self.empty))
        self.assertEqual(find_invariant_violations(), [])

    def test_book_adjustment_positive_negative_stale_and_cross_account_bucket(self):
        # Positive gap (+35,25).
        services.record_bank_balance_snapshot(
            account=self.checking, actual_balance=Decimal("1035.25"), actor=self.admin
        )
        # Bucket from another account is rejected without mutating the ledger.
        resp = self.client.post(
            reverse("account_adjust_gap", args=[self.checking.pk]),
            {
                "bucket": self.reserve.pk,
                "label": "Wrong bucket",
                "date": "2026-12-12",
                "note": "",
                "expected_gap": "35.25",
            },
        )
        self.assertRedirects(resp, reverse("account_detail", args=[self.checking.pk]))
        self.assertEqual(LedgerEntry.objects.count(), 1)

        # Stale expected_gap is rejected without mutating the ledger.
        resp = self.client.post(
            reverse("account_adjust_gap", args=[self.checking.pk]),
            {
                "bucket": self.main.pk,
                "label": "Stale",
                "date": "2026-12-12",
                "note": "",
                "expected_gap": "10.00",
            },
        )
        self.assertRedirects(resp, reverse("account_detail", args=[self.checking.pk]))
        self.assertEqual(LedgerEntry.objects.count(), 1)

        # Valid positive adjustment.
        resp = self.client.post(
            reverse("account_adjust_gap", args=[self.checking.pk]),
            {
                "bucket": self.main.pk,
                "label": "Interest adjustment",
                "date": "2026-12-12",
                "note": "December interest",
                "expected_gap": "35.25",
            },
        )
        self.assertRedirects(resp, reverse("account_detail", args=[self.checking.pk]))
        self.assertEqual(selectors.account_calculated_balance(self.checking), Decimal("1035.25"))
        self.assertEqual(selectors.system_total(), Decimal("1035.25"))
        self.assertEqual(selectors.account_read_model(self.checking)["gap"], Decimal("0.00"))

        # Double-submit does not create a duplicate adjustment entry.
        self.client.post(
            reverse("account_adjust_gap", args=[self.checking.pk]),
            {
                "bucket": self.main.pk,
                "label": "Interest adjustment",
                "date": "2026-12-12",
                "note": "December interest",
                "expected_gap": "35.25",
            },
        )
        self.assertEqual(LedgerEntry.objects.count(), 2)

        # Negative gap (-50,00) booked into empty Food bucket (negative balance allowed).
        services.record_bank_balance_snapshot(
            account=self.checking, actual_balance=Decimal("985.25"), actor=self.admin
        )
        self.client.post(
            reverse("account_adjust_gap", args=[self.checking.pk]),
            {
                "bucket": self.food.pk,
                "label": "Balance adjustment",
                "date": "2026-12-13",
                "note": "Unlogged cash withdrawal",
                "expected_gap": "-50.00",
            },
        )
        self.assertEqual(selectors.bucket_balance(self.food), Decimal("-50.00"))
        self.assertEqual(selectors.account_calculated_balance(self.checking), Decimal("985.25"))
        self.assertEqual(selectors.system_total(), Decimal("985.25"))
        self.assertEqual(selectors.account_read_model(self.checking)["gap"], Decimal("0.00"))
        self.assertEqual(find_invariant_violations(), [])

    def test_account_without_active_buckets_prompts_to_create_bucket_for_adjustment(self):
        services.record_bank_balance_snapshot(
            account=self.empty, actual_balance=Decimal("50.00"), actor=self.admin
        )
        resp = self.client.get(reverse("account_detail", args=[self.empty.pk]))
        self.assertContains(resp, "Create an active bucket in this account before booking a balance adjustment.")
        self.assertContains(resp, "+ Add bucket")
