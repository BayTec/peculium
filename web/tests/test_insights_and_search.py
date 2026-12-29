from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from ledger import services
from web.models import complete_initial_setup


class InsightsSearchArchiveWebTests(TestCase):
    def setUp(self):
        self.admin = complete_initial_setup(
            username="admin",
            email="admin@example.com",
            password="StrongPassword123!",
        )
        self.client.force_login(self.admin)
        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.income = services.create_bucket(bank_account=self.checking, name="Income")
        self.groceries = services.create_bucket(bank_account=self.checking, name="Groceries")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")

        services.record_external_entry(
            bucket=self.income,
            amount=Decimal("2000.00"),
            label="Salary",
            date=date(2026, 12, 1),
            actor=self.admin,
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-250.00"),
            label="REWE",
            note="Groceries",
            date=date(2026, 12, 4),
            actor=self.admin,
        )
        services.transfer_between_buckets(
            source=self.income,
            destination=self.reserve,
            amount=Decimal("500.00"),
            note="To savings",
            date=date(2026, 12, 2),
            actor=self.admin,
        )

    def test_auth_required_for_new_routes(self):
        self.client.logout()
        for url in (
            reverse("insights"),
            reverse("transaction_search"),
            reverse("archive"),
        ):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302)
            self.assertIn(reverse("login"), resp["Location"])

    def test_insights_presets_charts_and_invalid_params(self):
        resp = self.client.get(reverse("insights"), {"preset": "month", "month": "2026-12"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "December 2026")
        self.assertContains(resp, "2.000,00€")
        self.assertContains(resp, "250,00€")
        self.assertContains(resp, "+1.750,00€")
        self.assertContains(resp, "87.5%")
        self.assertContains(resp, "1 internal transfer")
        self.assertContains(resp, "<svg")

        # Other presets
        for params in (
            {"preset": "last_3m"},
            {"preset": "last_6m", "trend_months": "12"},
            {"preset": "last_12m"},
            {"preset": "ytd"},
            {"preset": "custom", "start_date": "2026-12-01", "end_date": "2026-12-31"},
            {"preset": "month", "month": "2026-12", "bucket": str(self.groceries.pk)},
        ):
            r = self.client.get(reverse("insights"), params)
            self.assertEqual(r.status_code, 200)

        # Invalid GET params gracefully render 200 with warning alert
        bad = self.client.get(reverse("insights"), {"preset": "month", "month": "invalid"})
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, "YYYY-MM")

        bad_range = self.client.get(
            reverse("insights"),
            {"preset": "custom", "start_date": "2026-12-31", "end_date": "2026-12-01"},
        )
        self.assertEqual(bad_range.status_code, 200)
        self.assertContains(bad_range, "End date must be on or after the start date.")

    def test_bucket_detail_renders_trend_charts_and_window_toggle(self):
        resp6 = self.client.get(reverse("bucket_detail", args=[self.groceries.pk]))
        self.assertEqual(resp6.status_code, 200)
        self.assertContains(resp6, "Spending &amp; balance trend")
        self.assertContains(resp6, "6-month UTC window")
        self.assertContains(resp6, "<svg")

        resp12 = self.client.get(
            reverse("bucket_detail", args=[self.groceries.pk]),
            {"months": "12"},
        )
        self.assertEqual(resp12.status_code, 200)
        self.assertContains(resp12, "12-month UTC window")

    def test_transaction_search_full_htmx_filters_and_pagination(self):
        resp = self.client.get(reverse("transaction_search"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Search &amp; filter transactions")
        self.assertContains(resp, "REWE")
        self.assertContains(resp, "Salary")
        self.assertContains(resp, "To savings")

        # HTMX partial returns only results fragment
        hx = self.client.get(
            reverse("transaction_search"),
            {"q": "REWE"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(hx.status_code, 200)
        self.assertNotContains(hx, "<!doctype html>")
        self.assertContains(hx, "REWE")
        self.assertNotContains(hx, "Salary")

        # Invalid date range handled cleanly
        bad = self.client.get(
            reverse("transaction_search"),
            {"date_from": "2026-12-31", "date_to": "2026-12-01"},
        )
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, "End date must be on or after the start date.")

        # Pagination (>50 rows) preserves filter querystring
        for i in range(52):
            services.record_external_entry(
                bucket=self.groceries,
                amount=Decimal("-1.00"),
                label=f"Coffee {i}",
                date=date(2026, 12, 10),
                actor=self.admin,
            )
        page1 = self.client.get(reverse("transaction_search"), {"q": "Coffee"})
        self.assertEqual(page1.status_code, 200)
        self.assertContains(page1, "Page 1 of 2")
        self.assertContains(page1, "q=Coffee")
        self.assertContains(page1, "page=2")

        page2 = self.client.get(
            reverse("transaction_search"), {"q": "Coffee", "page": "2"}
        )
        self.assertEqual(page2.status_code, 200)
        self.assertContains(page2, "Page 2 of 2")

    def test_archive_view_unarchive_and_delete_respect_next(self):
        old_acct = services.create_account(name="Old Empty")
        services.archive_account(old_acct)
        old_bucket = services.create_bucket(bank_account=self.checking, name="Old Bucket")
        services.archive_bucket(old_bucket)

        resp = self.client.get(reverse("archive"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Old Empty")
        self.assertContains(resp, "Old Bucket")

        unarch = self.client.post(
            reverse("bucket_unarchive", args=[old_bucket.pk]),
            {"next": reverse("archive")},
        )
        self.assertRedirects(unarch, reverse("archive"))
        old_bucket.refresh_from_db()
        self.assertFalse(old_bucket.archived)

        delete = self.client.post(
            reverse("account_delete", args=[old_acct.pk]),
            {"next": reverse("archive")},
        )
        self.assertRedirects(delete, reverse("archive"))
