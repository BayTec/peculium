from decimal import Decimal

from django.test import SimpleTestCase

from web import charts


class ChartBuilderTests(SimpleTestCase):
    def test_cashflow_chart_empty_and_populated(self):
        empty = charts.build_cashflow_chart([])
        self.assertFalse(empty["has_data"])
        self.assertEqual(empty["groups"], [])

        all_zero = charts.build_cashflow_chart(
            [
                {
                    "month_str": "2026-12",
                    "short_label": "Dec 26",
                    "label": "December 2026",
                    "external_income": Decimal("0.00"),
                    "external_spending": Decimal("0.00"),
                    "net_savings": Decimal("0.00"),
                }
            ]
        )
        self.assertFalse(all_zero["has_data"])
        self.assertEqual(all_zero["groups"][0]["income_bar"]["height"], "0.0")
        self.assertEqual(all_zero["groups"][0]["spending_bar"]["height"], "0.0")

        populated = charts.build_cashflow_chart(
            [
                {
                    "month_str": "2026-11",
                    "short_label": "Nov 26",
                    "label": "November 2026",
                    "external_income": Decimal("2000.00"),
                    "external_spending": Decimal("500.00"),
                    "net_savings": Decimal("1500.00"),
                },
                {
                    "month_str": "2026-12",
                    "short_label": "Dec 26",
                    "label": "December 2026",
                    "external_income": Decimal("1000.00"),
                    "external_spending": Decimal("1500.00"),
                    "net_savings": Decimal("-500.00"),
                },
            ]
        )
        self.assertTrue(populated["has_data"])
        self.assertEqual(len(populated["groups"]), 2)
        self.assertEqual(populated["groups"][0]["income_bar"]["formatted"], "2.000,00€")
        self.assertGreater(
            Decimal(populated["groups"][0]["income_bar"]["height"]),
            Decimal(populated["groups"][0]["spending_bar"]["height"]),
        )

    def test_bucket_spending_chart_average_line(self):
        series = [
            {
                "short_label": "Nov 26",
                "label": "November 2026",
                "external_spending": Decimal("100.00"),
            },
            {
                "short_label": "Dec 26",
                "label": "December 2026",
                "external_spending": Decimal("200.00"),
            },
        ]
        chart = charts.build_bucket_spending_chart(series, average_spending=Decimal("150.00"))
        self.assertTrue(chart["has_data"])
        self.assertIsNotNone(chart["average_line_y"])
        self.assertEqual(chart["average_formatted"], "150,00€")

        zero_chart = charts.build_bucket_spending_chart(
            [{"short_label": "Dec 26", "label": "December 2026", "external_spending": Decimal("0.00")}],
            average_spending=Decimal("0.00"),
        )
        self.assertFalse(zero_chart["has_data"])
        self.assertIsNone(zero_chart["average_line_y"])

    def test_bucket_balance_chart_positive_negative_and_mixed(self):
        mixed = charts.build_bucket_balance_chart(
            [
                {"short_label": "Oct 26", "label": "October 2026", "closing_balance": Decimal("-100.00")},
                {"short_label": "Nov 26", "label": "November 2026", "closing_balance": Decimal("0.00")},
                {"short_label": "Dec 26", "label": "December 2026", "closing_balance": Decimal("150.00")},
            ]
        )
        self.assertTrue(mixed["has_data"])
        self.assertTrue(mixed["has_negative"])
        self.assertIsNotNone(mixed["zero_line_y"])
        self.assertTrue(mixed["points"][0]["is_negative"])
        self.assertFalse(mixed["points"][2]["is_negative"])
        self.assertEqual(mixed["points"][0]["formatted"], "-100,00€")
        self.assertEqual(mixed["points"][2]["formatted"], "150,00€")

        neg_only = charts.build_bucket_balance_chart(
            [{"short_label": "Dec 26", "label": "December 2026", "closing_balance": Decimal("-50.00")}]
        )
        self.assertTrue(neg_only["has_negative"])
        self.assertIsNotNone(neg_only["zero_line_y"])
