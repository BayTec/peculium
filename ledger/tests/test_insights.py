from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from ledger import insights, selectors, services


class InsightsPeriodTests(TestCase):
    def test_resolve_period_month_default_and_explicit(self):
        default_period = insights.resolve_period("month", today=date(2026, 12, 15))
        self.assertEqual(default_period["start_date"], date(2026, 12, 1))
        self.assertEqual(default_period["end_date"], date(2026, 12, 31))
        self.assertEqual(default_period["compare_start"], date(2026, 11, 1))
        self.assertEqual(default_period["compare_end"], date(2026, 11, 30))
        self.assertEqual(default_period["month_str"], "2026-12")
        self.assertEqual(default_period["prev_month"], "2026-11")
        self.assertEqual(default_period["next_month"], "2027-01")

        feb = insights.resolve_period("month", month="2024-02")
        self.assertEqual(feb["start_date"], date(2024, 2, 1))
        self.assertEqual(feb["end_date"], date(2024, 2, 29))
        self.assertEqual(feb["compare_start"], date(2024, 1, 1))
        self.assertEqual(feb["compare_end"], date(2024, 1, 31))

    def test_resolve_period_rolling_presets(self):
        p3 = insights.resolve_period("last_3m", today=date(2026, 5, 10))
        self.assertEqual(p3["start_date"], date(2026, 3, 1))
        self.assertEqual(p3["end_date"], date(2026, 5, 31))
        self.assertEqual(p3["compare_start"], date(2025, 12, 1))
        self.assertEqual(p3["compare_end"], date(2026, 2, 28))

        p6 = insights.resolve_period("last_6m", today=date(2026, 5, 10))
        self.assertEqual(p6["start_date"], date(2025, 12, 1))
        self.assertEqual(p6["end_date"], date(2026, 5, 31))
        self.assertEqual(p6["compare_start"], date(2025, 6, 1))
        self.assertEqual(p6["compare_end"], date(2025, 11, 30))

        p12 = insights.resolve_period("last_12m", today=date(2026, 5, 10))
        self.assertEqual(p12["start_date"], date(2025, 6, 1))
        self.assertEqual(p12["end_date"], date(2026, 5, 31))
        self.assertEqual(p12["compare_start"], date(2024, 6, 1))
        self.assertEqual(p12["compare_end"], date(2025, 5, 31))

    def test_resolve_period_ytd_clamps_leap_day(self):
        ytd = insights.resolve_period("ytd", today=date(2024, 2, 29))
        self.assertEqual(ytd["start_date"], date(2024, 1, 1))
        self.assertEqual(ytd["end_date"], date(2024, 2, 29))
        self.assertEqual(ytd["compare_start"], date(2023, 1, 1))
        self.assertEqual(ytd["compare_end"], date(2023, 2, 28))

    def test_resolve_period_custom_and_invalid(self):
        custom = insights.resolve_period(
            "custom",
            start_date=date(2026, 4, 10),
            end_date=date(2026, 4, 19),
        )
        self.assertEqual(custom["compare_start"], date(2026, 3, 31))
        self.assertEqual(custom["compare_end"], date(2026, 4, 9))

        with self.assertRaises(ValidationError):
            insights.resolve_period("bogus")
        with self.assertRaises(ValidationError):
            insights.resolve_period("month", month="2026-13")
        with self.assertRaises(ValidationError):
            insights.resolve_period("month", month="not-a-month")
        with self.assertRaises(ValidationError):
            insights.resolve_period(
                "custom",
                start_date=date(2026, 5, 1),
                end_date=date(2026, 4, 1),
            )


class InsightsSummaryAndTrendTests(TestCase):
    def setUp(self):
        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.income_bucket = services.create_bucket(bank_account=self.checking, name="Income")
        self.groceries = services.create_bucket(bank_account=self.checking, name="Groceries")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")

    def test_period_summary_excludes_transfers_and_includes_archived(self):
        # Previous month (Nov 2026)
        services.record_external_entry(
            bucket=self.income_bucket,
            amount=Decimal("2000.00"),
            label="Salary",
            date=date(2026, 11, 1),
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-300.00"),
            label="Food",
            date=date(2026, 11, 10),
        )

        # Current month (Dec 2026)
        services.record_external_entry(
            bucket=self.income_bucket,
            amount=Decimal("3000.00"),
            label="Salary",
            date=date(2026, 12, 1),
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-450.00"),
            label="Groceries",
            date=date(2026, 12, 5),
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-50.00"),
            label="Bakery",
            date=date(2026, 12, 12),
        )
        # Same-account and cross-account transfers MUST NOT count as income/spending.
        services.transfer_between_buckets(
            source=self.income_bucket,
            destination=self.groceries,
            amount=Decimal("600.00"),
            date=date(2026, 12, 2),
        )
        services.transfer_between_buckets(
            source=self.income_bucket,
            destination=self.reserve,
            amount=Decimal("1000.00"),
            date=date(2026, 12, 3),
        )

        # Archived bucket in an archived account with Dec external spending MUST stay included.
        old_acct = services.create_account(name="Old Card")
        old_bucket = services.create_bucket(bank_account=old_acct, name="Travel")
        services.record_external_entry(
            bucket=old_bucket,
            amount=Decimal("-100.00"),
            label="Train",
            date=date(2026, 12, 15),
        )
        services.archive_bucket(old_bucket)
        services.archive_account(old_acct)

        summary = insights.period_summary(
            date(2026, 12, 1),
            date(2026, 12, 31),
            compare_start=date(2026, 11, 1),
            compare_end=date(2026, 11, 30),
        )
        self.assertEqual(summary["external_income"], Decimal("3000.00"))
        self.assertEqual(summary["external_spending"], Decimal("600.00"))
        self.assertEqual(summary["net_savings"], Decimal("2400.00"))
        self.assertEqual(summary["savings_rate"], Decimal("80.0"))
        self.assertEqual(summary["external_entry_count"], 4)
        self.assertEqual(summary["transfer_count"], 2)

        # Period-over-period deltas
        self.assertTrue(summary["has_comparison"])
        self.assertEqual(summary["income_delta"], Decimal("1000.00"))
        self.assertEqual(summary["spending_delta"], Decimal("300.00"))
        self.assertEqual(summary["net_delta"], Decimal("700.00"))

        # Bucket breakdown sums reconcile exactly with totals
        sum_spending = sum(
            (r["external_spending"] for r in summary["bucket_breakdown"]),
            Decimal("0.00"),
        )
        sum_income = sum(
            (r["external_income"] for r in summary["bucket_breakdown"]),
            Decimal("0.00"),
        )
        self.assertEqual(sum_spending, summary["external_spending"])
        self.assertEqual(sum_income, summary["external_income"])

        # Top spender is Groceries (500 / 600 = 83.3%)
        top = summary["bucket_breakdown"][0]
        self.assertEqual(top["bucket_name"], "Groceries")
        self.assertEqual(top["external_spending"], Decimal("500.00"))
        self.assertEqual(top["spending_share_pct"], Decimal("83.3"))
        self.assertEqual(top["previous_spending"], Decimal("300.00"))
        self.assertEqual(top["spending_delta"], Decimal("200.00"))

        # Archived bucket flagged properly
        archived_row = next(
            r for r in summary["bucket_breakdown"] if r["bucket_id"] == old_bucket.pk
        )
        self.assertTrue(archived_row["archived"])
        self.assertEqual(archived_row["external_spending"], Decimal("100.00"))

    def test_period_summary_shortfall_zero_income_and_currency_validation(self):
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-120.50"),
            label="Groceries",
            date=date(2026, 8, 5),
        )
        summary = insights.period_summary(date(2026, 8, 1), date(2026, 8, 31))
        self.assertEqual(summary["external_income"], Decimal("0.00"))
        self.assertEqual(summary["external_spending"], Decimal("120.50"))
        self.assertEqual(summary["net_savings"], Decimal("-120.50"))
        self.assertIsNone(summary["savings_rate"])
        self.assertFalse(summary["has_comparison"])

        with self.assertRaises(ValidationError):
            insights.period_summary(date(2026, 8, 1), date(2026, 8, 31), currency="USD")

    def test_monthly_cashflow_trend_preserves_zero_months_and_system_total(self):
        # Prior to 6-month window (Jul-Dec 2026)
        services.record_external_entry(
            bucket=self.income_bucket,
            amount=Decimal("500.00"),
            label="Opening",
            date=date(2026, 5, 1),
        )
        services.record_external_entry(
            bucket=self.income_bucket,
            amount=Decimal("1000.00"),
            label="Salary",
            date=date(2026, 8, 1),
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-200.00"),
            label="Food",
            date=date(2026, 8, 15),
        )
        services.transfer_between_buckets(
            source=self.income_bucket,
            destination=self.reserve,
            amount=Decimal("400.00"),
            date=date(2026, 9, 1),
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-100.00"),
            label="Food",
            date=date(2026, 12, 10),
        )

        trend = insights.monthly_cashflow_trend(end_month=(2026, 12), months=6)
        self.assertEqual(trend["month_count"], 6)
        self.assertEqual(trend["opening_system_total"], Decimal("500.00"))
        self.assertEqual(trend["total_income"], Decimal("1000.00"))
        self.assertEqual(trend["total_spending"], Decimal("300.00"))
        self.assertEqual(trend["total_net"], Decimal("700.00"))
        self.assertEqual(trend["months"][0]["month_str"], "2026-07")
        self.assertEqual(trend["months"][0]["external_income"], Decimal("0.00"))
        # Transfer-only month (September) stays zero for income/spending.
        sep = trend["months"][2]
        self.assertEqual(sep["month_str"], "2026-09")
        self.assertEqual(sep["external_income"], Decimal("0.00"))
        self.assertEqual(sep["external_spending"], Decimal("0.00"))
        self.assertEqual(sep["ending_system_total"], Decimal("1300.00"))

        self.assertEqual(
            trend["months"][-1]["ending_system_total"],
            selectors.system_total(currency="EUR"),
        )

    def test_bucket_trend_includes_transfers_and_flags_negative_balances(self):
        # Pre-window balance
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("50.00"),
            label="Seed",
            date=date(2026, 6, 1),
        )
        # Oct: overspend into negative (-150 -> closing -100)
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-150.00"),
            label="Big shop",
            date=date(2026, 10, 5),
        )
        # Nov: fund via transfer +200, spend 50 -> closing +50
        services.transfer_between_buckets(
            source=self.income_bucket,
            destination=self.groceries,
            amount=Decimal("200.00"),
            date=date(2026, 11, 1),
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-50.00"),
            label="Food",
            date=date(2026, 11, 10),
        )
        # Dec: spend 100, transfer out 20 -> closing -70
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-100.00"),
            label="Food",
            date=date(2026, 12, 3),
        )
        services.transfer_between_buckets(
            source=self.groceries,
            destination=self.reserve,
            amount=Decimal("20.00"),
            date=date(2026, 12, 8),
        )

        trend = insights.bucket_trend(self.groceries, end_month=(2026, 12), months=6)
        self.assertEqual(trend["opening_balance"], Decimal("50.00"))
        self.assertEqual(trend["total_spending"], Decimal("300.00"))
        self.assertEqual(trend["average_monthly_spending"], Decimal("50.00"))
        self.assertEqual(trend["latest_spending"], Decimal("100.00"))
        self.assertEqual(trend["latest_vs_average_delta"], Decimal("50.00"))
        self.assertEqual(trend["min_balance"], Decimal("-100.00"))
        self.assertEqual(trend["max_balance"], Decimal("50.00"))

        oct_row = next(m for m in trend["months"] if m["month_str"] == "2026-10")
        self.assertTrue(oct_row["has_negative_balance"])
        self.assertEqual(oct_row["closing_balance"], Decimal("-100.00"))

        nov_row = next(m for m in trend["months"] if m["month_str"] == "2026-11")
        self.assertFalse(nov_row["has_negative_balance"])
        self.assertEqual(nov_row["transfers_in"], Decimal("200.00"))
        self.assertEqual(nov_row["external_spending"], Decimal("50.00"))
        self.assertEqual(nov_row["closing_balance"], Decimal("50.00"))

        dec_row = trend["months"][-1]
        self.assertEqual(dec_row["transfers_out"], Decimal("20.00"))
        self.assertEqual(dec_row["closing_balance"], selectors.bucket_balance(self.groceries))
        self.assertEqual(trend["current_balance"], selectors.bucket_balance(self.groceries))

    def test_insights_and_trends_avoid_sqlite_float_sum_drift(self):
        # Pre-window entries summing to exact 0.00 (SQLite float SUM yields -6.39e-14).
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("1153.57"),
            label="Pre seed",
            date=date(2026, 1, 10),
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-1100.00"),
            label="Pre rent",
            date=date(2026, 1, 11),
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-53.57"),
            label="Pre utilities",
            date=date(2026, 1, 12),
        )
        # In-window entries also summing to exact 0.00.
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("1153.57"),
            label="Dec seed",
            date=date(2026, 12, 10),
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-1100.00"),
            label="Dec rent",
            date=date(2026, 12, 11),
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-53.57"),
            label="Dec utilities",
            date=date(2026, 12, 12),
        )

        summary = insights.period_summary(
            date(2026, 12, 1),
            date(2026, 12, 31),
            currency="EUR",
        )
        row = next(r for r in summary["bucket_breakdown"] if r["bucket_id"] == self.groceries.pk)
        self.assertEqual(row["current_balance"], Decimal("0.00"))
        self.assertEqual(str(row["current_balance"]), "0.00")
        self.assertFalse(row["current_balance"] < 0)
        self.assertFalse(row["current_balance"].is_signed())

        cashflow = insights.monthly_cashflow_trend(end_month=(2026, 12), months=6)
        self.assertEqual(cashflow["opening_system_total"], Decimal("0.00"))
        self.assertEqual(str(cashflow["opening_system_total"]), "0.00")
        self.assertFalse(cashflow["opening_system_total"].is_signed())

        trend = insights.bucket_trend(self.groceries, end_month=(2026, 12), months=6)
        self.assertEqual(trend["opening_balance"], Decimal("0.00"))
        self.assertEqual(str(trend["opening_balance"]), "0.00")
        self.assertFalse(trend["opening_balance"].is_signed())
        self.assertEqual(trend["current_balance"], Decimal("0.00"))
        self.assertEqual(str(trend["current_balance"]), "0.00")
        self.assertFalse(trend["current_balance"].is_signed())
        self.assertEqual(trend["min_balance"], Decimal("0.00"))
        self.assertEqual(trend["max_balance"], Decimal("0.00"))
        for month_row in trend["months"]:
            self.assertFalse(month_row["has_negative_balance"])
