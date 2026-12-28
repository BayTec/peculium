from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from ledger import selectors, services
from ledger.invariants import find_invariant_violations
from ledger.models import LedgerEntry
from web.models import complete_initial_setup

User = get_user_model()


class TransactionAndTransferViewTests(TestCase):
    def setUp(self):
        self.admin = complete_initial_setup(username="admin", password="StrongPass!99")
        self.member = User.objects.create_user(username="member", password="StrongPass!99")
        self.client.force_login(self.admin)

        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.main = services.create_bucket(bank_account=self.checking, name="Main")
        self.food = services.create_bucket(bank_account=self.checking, name="Food")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")

    def test_external_transaction_crud_and_validation(self):
        # Income with comma decimal.
        self.client.post(
            reverse("transaction_create"),
            {
                "direction": "income",
                "bucket": self.main.pk,
                "amount": "1500,25",
                "label": "Salary",
                "date": "2026-12-01",
                "note": "December",
            },
        )
        # Expense with dot decimal.
        self.client.post(
            reverse("transaction_create"),
            {
                "direction": "expense",
                "bucket": self.food.pk,
                "amount": "54.44",
                "label": "Groceries",
                "date": "2026-12-02",
                "note": "",
            },
        )
        self.assertEqual(selectors.system_total(), Decimal("1445.81"))

        # Invalid amounts (>2 decimals, zero, non-numeric) are rejected.
        for bad in ("10.123", "0", "0,00", "-5,00", "abc"):
            with self.subTest(amount=bad):
                resp = self.client.post(
                    reverse("transaction_create"),
                    {
                        "direction": "expense",
                        "bucket": self.food.pk,
                        "amount": bad,
                        "label": "Bad",
                        "date": "2026-12-02",
                    },
                )
                self.assertEqual(resp.status_code, 200)
        self.assertEqual(LedgerEntry.objects.count(), 2)

        # Edit by another household user records updated_by.
        groceries = LedgerEntry.objects.get(label="Groceries")
        self.client.force_login(self.member)
        self.client.post(
            reverse("transaction_edit", args=[groceries.pk]),
            {
                "direction": "expense",
                "bucket": self.food.pk,
                "amount": "60,00",
                "label": "Groceries Weekly",
                "date": "2026-12-03",
                "note": "Updated",
            },
        )
        groceries.refresh_from_db()
        self.assertEqual(groceries.amount, Decimal("-60.00"))
        self.assertEqual(groceries.label, "Groceries Weekly")
        self.assertEqual(groceries.created_by, self.admin)
        self.assertEqual(groceries.updated_by, self.member)
        self.assertEqual(selectors.system_total(), Decimal("1440.25"))

        # Delete entry.
        self.client.post(reverse("transaction_delete", args=[groceries.pk]))
        self.assertFalse(LedgerEntry.objects.filter(pk=groceries.pk).exists())
        self.assertEqual(selectors.system_total(), Decimal("1500.25"))
        self.assertEqual(find_invariant_violations(), [])

    def test_cross_account_and_same_account_transfer_crud_and_histories(self):
        services.record_external_entry(
            bucket=self.main,
            amount=Decimal("200.00"),
            label="Salary",
            actor=self.admin,
        )

        # Cross-account transfer Checking/Main -> Savings/Reserve.
        self.client.post(
            reverse("transfer_create"),
            {
                "source": self.main.pk,
                "destination": self.reserve.pk,
                "amount": "75,50",
                "date": "2026-12-05",
                "note": "Emergency fund",
            },
        )
        self.assertEqual(selectors.account_calculated_balance(self.checking), Decimal("124.50"))
        self.assertEqual(selectors.account_calculated_balance(self.savings), Decimal("75.50"))
        self.assertEqual(selectors.system_total(), Decimal("200.00"))

        leg = LedgerEntry.objects.filter(transfer_group__isnull=False).first()
        group = leg.transfer_group

        # Transfer leg cannot be edited through external transaction endpoint.
        self.assertEqual(
            self.client.get(reverse("transaction_edit", args=[leg.pk])).status_code, 404
        )
        self.assertEqual(
            self.client.post(reverse("transaction_delete", args=[leg.pk])).status_code, 404
        )

        # Visible in BOTH account histories with clear source/destination labels.
        checking_html = self.client.get(reverse("account_detail", args=[self.checking.pk]))
        savings_html = self.client.get(reverse("account_detail", args=[self.savings.pk]))
        self.assertContains(checking_html, "Checking / Main")
        self.assertContains(checking_html, "Savings / Reserve")
        self.assertContains(checking_html, "-75,50€")
        self.assertContains(savings_html, "Checking / Main")
        self.assertContains(savings_html, "Savings / Reserve")
        self.assertContains(savings_html, "+75,50€")

        # Edit transfer atomically (switch to higher amount).
        self.client.post(
            reverse("transfer_edit", args=[group]),
            {
                "source": self.main.pk,
                "destination": self.reserve.pk,
                "amount": "100.00",
                "date": "2026-12-06",
                "note": "Increased",
            },
        )
        self.assertEqual(selectors.account_calculated_balance(self.checking), Decimal("100.00"))
        self.assertEqual(selectors.account_calculated_balance(self.savings), Decimal("100.00"))
        self.assertEqual(selectors.system_total(), Decimal("200.00"))

        # Same-account transfer preserves account balance and collapses in account history.
        self.client.post(
            reverse("transfer_create"),
            {
                "source": self.main.pk,
                "destination": self.food.pk,
                "amount": "30,00",
                "date": "2026-12-07",
                "note": "Food budget",
            },
        )
        self.assertEqual(selectors.account_calculated_balance(self.checking), Decimal("100.00"))
        checking_html = self.client.get(reverse("account_detail", args=[self.checking.pk]))
        self.assertContains(checking_html, "Internal transfer:")
        self.assertContains(checking_html, "30,00€")

        # Deleting cross-account transfer removes BOTH legs atomically.
        self.client.post(reverse("transfer_delete", args=[group]))
        self.assertEqual(LedgerEntry.objects.filter(transfer_group=group).count(), 0)
        self.assertEqual(selectors.account_calculated_balance(self.checking), Decimal("200.00"))
        self.assertEqual(selectors.account_calculated_balance(self.savings), Decimal("0.00"))
        self.assertEqual(selectors.system_total(), Decimal("200.00"))
        self.assertEqual(find_invariant_violations(), [])

    def test_editing_entry_with_archived_bucket_succeeds(self):
        entry = services.record_external_entry(
            bucket=self.food,
            amount=Decimal("-10.00"),
            label="Snack",
            actor=self.admin,
        )
        services.archive_bucket(self.food)

        resp = self.client.post(
            reverse("transaction_edit", args=[entry.pk]),
            {
                "direction": "expense",
                "bucket": self.food.pk,
                "amount": "12,50",
                "label": "Snack updated",
                "date": "2026-12-08",
                "note": "",
            },
        )
        self.assertRedirects(resp, reverse("account_detail", args=[self.checking.pk]))
        entry.refresh_from_db()
        self.assertEqual(entry.amount, Decimal("-12.50"))
        self.assertEqual(entry.label, "Snack updated")
        self.assertEqual(find_invariant_violations(), [])
