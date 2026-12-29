from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from ledger import services
from ledger.models import LedgerEntry, RecurringOccurrence, RecurringRule, TransactionTemplate

User = get_user_model()


class TemplatesAndRecurringWebTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="alice", password="strong-password-123")
        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.main = services.create_bucket(bank_account=self.checking, name="Main")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")
        self.client.force_login(self.user)

    def test_requires_authentication(self):
        self.client.logout()
        for url in (
            reverse("template_list"),
            reverse("template_create"),
            reverse("recurring_list"),
            reverse("recurring_create"),
            reverse("settings"),
        ):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302)
            self.assertIn(reverse("login"), resp["Location"])

    def test_template_create_edit_run_with_tweaks_and_delete(self):
        resp = self.client.post(
            reverse("template_create"),
            {
                "name": "Groceries",
                "kind": "external",
                "direction": "expense",
                "bucket": self.main.pk,
                "amount": "54,44",
                "label": "Supermarket",
                "note": "Weekly shop",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        tpl = TransactionTemplate.objects.get(name="Groceries")
        self.assertEqual(tpl.amount, Decimal("-54.44"))

        # Run template with tweaked amount (comma format)
        run_url = reverse("template_run", args=[tpl.pk])
        self.assertEqual(self.client.get(run_url).status_code, 200)
        resp = self.client.post(
            run_url,
            {
                "direction": "expense",
                "bucket": self.main.pk,
                "amount": "61,20",
                "label": "Supermarket extra",
                "date": "2026-12-20",
                "note": "Guests",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        tpl.refresh_from_db()
        self.assertEqual(tpl.amount, Decimal("-54.44"))
        self.assertEqual(services.system_total(), Decimal("-61.20"))

        # Delete template keeps booked entry
        self.client.post(reverse("template_delete", args=[tpl.pk]))
        self.assertEqual(TransactionTemplate.objects.count(), 0)
        self.assertEqual(LedgerEntry.objects.count(), 1)

    def test_recurring_manual_due_banner_post_skip_and_double_post_safety(self):
        rule = services.create_recurring_rule(
            name="Monthly savings",
            kind=RecurringRule.KIND_TRANSFER,
            amount=Decimal("100.00"),
            source_bucket=self.main,
            destination_bucket=self.reserve,
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2026, 1, 15),
            posting_mode=RecurringRule.MODE_MANUAL,
        )
        dash = self.client.get(reverse("dashboard"))
        self.assertContains(dash, "Review due items")

        post_url = reverse("recurring_occurrence_post", args=[rule.pk, "2026-01-15"])
        resp1 = self.client.post(post_url, follow=True)
        self.assertEqual(resp1.status_code, 200)
        resp2 = self.client.post(post_url, follow=True)
        self.assertContains(resp2, "already posted")
        self.assertEqual(LedgerEntry.objects.count(), 2)  # 1 two-leg transfer

        skip_url = reverse("recurring_occurrence_skip", args=[rule.pk, "2026-02-15"])
        resp3 = self.client.post(skip_url, follow=True)
        self.assertContains(resp3, "Skipped")
        self.assertEqual(LedgerEntry.objects.count(), 2)
        self.assertEqual(
            RecurringOccurrence.objects.get(rule=rule, scheduled_date=date(2026, 2, 15)).status,
            RecurringOccurrence.STATUS_SKIPPED,
        )

        # Pause & resume & delete via UI
        toggle_url = reverse("recurring_toggle_active", args=[rule.pk])
        self.client.post(toggle_url)
        rule.refresh_from_db()
        self.assertFalse(rule.is_active)
        self.client.post(toggle_url)
        rule.refresh_from_db()
        self.assertTrue(rule.is_active)

        detail = self.client.get(reverse("recurring_detail", args=[rule.pk]))
        self.assertContains(detail, "Edit transfer")

        self.client.post(reverse("recurring_delete", args=[rule.pk]))
        self.assertEqual(RecurringRule.objects.count(), 0)
        self.assertEqual(LedgerEntry.objects.count(), 2)

    def test_recurring_create_and_edit_future_only_via_ui(self):
        resp = self.client.post(
            reverse("recurring_create"),
            {
                "name": "Salary",
                "kind": "external",
                "direction": "income",
                "bucket": self.main.pk,
                "amount": "2.500,00",
                "label": "Salary",
                "note": "",
                "frequency": "monthly",
                "start_date": "2026-01-31",
                "end_date": "",
                "posting_mode": "automatic",
                "is_active": "on",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        rule = RecurringRule.objects.get(name="Salary")
        self.assertEqual(rule.amount, Decimal("2500.00"))

        occ, _ = services.post_recurring_occurrence(
            rule,
            scheduled_date=date(2026, 1, 31),
            trigger=RecurringOccurrence.TRIGGER_AUTOMATIC,
        )
        resp = self.client.post(
            reverse("recurring_edit", args=[rule.pk]),
            {
                "name": "Salary",
                "kind": "external",
                "direction": "income",
                "bucket": self.main.pk,
                "amount": "2.800,00",
                "label": "Salary updated",
                "note": "Raise",
                "frequency": "monthly",
                "start_date": "2026-01-31",
                "end_date": "",
                "posting_mode": "automatic",
                "is_active": "on",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        occ.ledger_entry.refresh_from_db()
        self.assertEqual(occ.ledger_entry.amount, Decimal("2500.00"))
        rule.refresh_from_db()
        self.assertEqual(rule.amount, Decimal("2800.00"))

    def test_variable_amount_template_ui_flow(self):
        resp = self.client.post(
            reverse("template_create"),
            {
                "name": "Market run",
                "kind": "external",
                "direction": "expense",
                "bucket": self.main.pk,
                "amount": "",
                "label": "Market",
                "note": "Varies each week",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Variable (−)")
        tpl = TransactionTemplate.objects.get(name="Market run")
        self.assertIsNone(tpl.amount)
        self.assertEqual(tpl.direction, "expense")

        # Running without amount shows validation error
        run_url = reverse("template_run", args=[tpl.pk])
        resp_missing = self.client.post(
            run_url,
            {
                "direction": "expense",
                "bucket": self.main.pk,
                "amount": "",
                "label": "Market",
                "date": "2026-12-29",
                "note": "Varies each week",
            },
        )
        self.assertEqual(resp_missing.status_code, 200)
        self.assertEqual(LedgerEntry.objects.count(), 0)

        # Running with entered amount books it and leaves template blank
        resp_ok = self.client.post(
            run_url,
            {
                "direction": "expense",
                "bucket": self.main.pk,
                "amount": "33,80",
                "label": "Market",
                "date": "2026-12-29",
                "note": "Varies each week",
            },
            follow=True,
        )
        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(services.system_total(), Decimal("-33.80"))
        tpl.refresh_from_db()
        self.assertIsNone(tpl.amount)

    def test_monthly_first_and_last_recurring_rule_ui_flow(self):
        resp = self.client.post(
            reverse("recurring_create"),
            {
                "name": "Month-end sweep",
                "kind": "transfer",
                "source_bucket": self.main.pk,
                "destination_bucket": self.reserve.pk,
                "amount": "300,00",
                "label": "",
                "note": "",
                "frequency": "monthly",
                "monthly_day_rule": "last",
                "start_date": "2026-04-30",
                "end_date": "",
                "posting_mode": "manual",
                "is_active": "on",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Last day of month")
        rule = RecurringRule.objects.get(name="Month-end sweep")
        self.assertEqual(rule.monthly_day_rule, RecurringRule.MONTHLY_DAY_LAST)
        self.assertEqual(rule.next_run_date, date(2026, 4, 30))

        resp_list = self.client.get(reverse("recurring_list"))
        self.assertContains(resp_list, "Last day of month")

        # Edit to first of month
        resp_edit = self.client.post(
            reverse("recurring_edit", args=[rule.pk]),
            {
                "name": "Month-start sweep",
                "kind": "transfer",
                "source_bucket": self.main.pk,
                "destination_bucket": self.reserve.pk,
                "amount": "300,00",
                "label": "",
                "note": "",
                "frequency": "monthly",
                "monthly_day_rule": "first",
                "start_date": "2026-04-30",
                "end_date": "",
                "posting_mode": "manual",
                "is_active": "on",
            },
            follow=True,
        )
        self.assertEqual(resp_edit.status_code, 200)
        self.assertContains(resp_edit, "1st of month")
        rule.refresh_from_db()
        self.assertEqual(rule.monthly_day_rule, RecurringRule.MONTHLY_DAY_FIRST)
