from datetime import date

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from ledger import recurrence


class RecurrenceMathTests(SimpleTestCase):
    def test_daily_and_weekly_progression(self):
        start = date(2026, 1, 10)
        self.assertEqual(
            recurrence.next_occurrence_date(start, frequency="daily", anchor_date=start),
            date(2026, 1, 11),
        )
        self.assertEqual(
            recurrence.next_occurrence_date(start, frequency="weekly", anchor_date=start),
            date(2026, 1, 17),
        )
        self.assertEqual(
            list(
                recurrence.iter_due_dates(
                    start,
                    as_of_date=date(2026, 1, 24),
                    frequency="weekly",
                    anchor_date=start,
                )
            ),
            [date(2026, 1, 10), date(2026, 1, 17), date(2026, 1, 24)],
        )

    def test_monthly_anchor_preserves_month_end_without_drift(self):
        anchor = date(2025, 1, 31)
        d1 = recurrence.next_occurrence_date(anchor, frequency="monthly", anchor_date=anchor)
        d2 = recurrence.next_occurrence_date(d1, frequency="monthly", anchor_date=anchor)
        d3 = recurrence.next_occurrence_date(d2, frequency="monthly", anchor_date=anchor)
        d4 = recurrence.next_occurrence_date(d3, frequency="monthly", anchor_date=anchor)
        self.assertEqual([d1, d2, d3, d4], [
            date(2025, 2, 28),
            date(2025, 3, 31),
            date(2025, 4, 30),
            date(2025, 5, 31),
        ])

        # Leap year Feb 29
        leap_anchor = date(2024, 1, 31)
        self.assertEqual(
            recurrence.next_occurrence_date(leap_anchor, frequency="monthly", anchor_date=leap_anchor),
            date(2024, 2, 29),
        )
        self.assertEqual(
            recurrence.next_occurrence_date(date(2024, 2, 29), frequency="monthly", anchor_date=leap_anchor),
            date(2024, 3, 31),
        )

        # Year rollover from Dec 31
        dec = date(2025, 12, 31)
        self.assertEqual(
            recurrence.next_occurrence_date(dec, frequency="monthly", anchor_date=dec),
            date(2026, 1, 31),
        )

    def test_yearly_leap_day_anchor_without_drift(self):
        anchor = date(2024, 2, 29)
        dates = list(
            recurrence.iter_due_dates(
                anchor,
                as_of_date=date(2028, 3, 1),
                frequency="yearly",
                anchor_date=anchor,
            )
        )
        self.assertEqual(
            dates,
            [
                date(2024, 2, 29),
                date(2025, 2, 28),
                date(2026, 2, 28),
                date(2027, 2, 28),
                date(2028, 2, 29),
            ],
        )

    def test_iter_due_dates_respects_end_date_and_none(self):
        self.assertEqual(
            list(
                recurrence.iter_due_dates(
                    None,
                    as_of_date=date(2026, 5, 1),
                    frequency="monthly",
                    anchor_date=date(2026, 1, 1),
                )
            ),
            [],
        )
        self.assertEqual(
            list(
                recurrence.iter_due_dates(
                    date(2026, 1, 1),
                    as_of_date=date(2026, 6, 1),
                    frequency="monthly",
                    anchor_date=date(2026, 1, 1),
                    end_date=date(2026, 3, 15),
                )
            ),
            [date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)],
        )

    def test_is_scheduled_date_o1_checks(self):
        self.assertTrue(
            recurrence.is_scheduled_date(
                date(2025, 2, 28),
                start_date=date(2025, 1, 31),
                frequency="monthly",
            )
        )
        self.assertFalse(
            recurrence.is_scheduled_date(
                date(2025, 3, 28),
                start_date=date(2025, 1, 31),
                frequency="monthly",
            )
        )
        self.assertTrue(
            recurrence.is_scheduled_date(
                date(2028, 2, 29),
                start_date=date(2024, 2, 29),
                frequency="yearly",
            )
        )
        self.assertTrue(
            recurrence.is_scheduled_date(
                date(2025, 2, 28),
                start_date=date(2024, 2, 29),
                frequency="yearly",
            )
        )
        self.assertFalse(
            recurrence.is_scheduled_date(
                date(2025, 2, 28),
                start_date=date(2024, 2, 29),
                frequency="yearly",
                end_date=date(2025, 1, 1),
            )
        )
        self.assertTrue(
            recurrence.is_scheduled_date(
                date(2026, 1, 24),
                start_date=date(2026, 1, 10),
                frequency="weekly",
            )
        )
        self.assertFalse(
            recurrence.is_scheduled_date(
                date(2026, 1, 25),
                start_date=date(2026, 1, 10),
                frequency="weekly",
            )
        )

    def test_first_occurrence_on_or_after(self):
        self.assertEqual(
            recurrence.first_occurrence_on_or_after(
                date(2025, 1, 31),
                target_date=date(2025, 2, 10),
                frequency="monthly",
            ),
            date(2025, 2, 28),
        )
        self.assertEqual(
            recurrence.first_occurrence_on_or_after(
                date(2025, 1, 31),
                target_date=date(2025, 3, 1),
                frequency="monthly",
            ),
            date(2025, 3, 31),
        )
        self.assertIsNone(
            recurrence.first_occurrence_on_or_after(
                date(2025, 1, 31),
                target_date=date(2025, 3, 1),
                frequency="monthly",
                end_date=date(2025, 3, 15),
            )
        )
        self.assertEqual(
            recurrence.first_occurrence_on_or_after(
                date(2024, 2, 29),
                target_date=date(2025, 3, 1),
                frequency="yearly",
            ),
            date(2026, 2, 28),
        )
        with self.assertRaises(ValidationError):
            recurrence.next_occurrence_date(
                date(2026, 1, 1),
                frequency="quarterly",
                anchor_date=date(2026, 1, 1),
            )

    def test_monthly_first_and_last_day_rules(self):
        # First of month starting mid-month rolls to next month's 1st
        start_mid = date(2026, 12, 29)
        first_due = recurrence.first_occurrence_on_or_after(
            start_mid,
            target_date=start_mid,
            frequency="monthly",
            monthly_day_rule="first",
        )
        self.assertEqual(first_due, date(2027, 1, 1))
        self.assertEqual(
            list(
                recurrence.iter_due_dates(
                    first_due,
                    as_of_date=date(2027, 3, 15),
                    frequency="monthly",
                    anchor_date=start_mid,
                    monthly_day_rule="first",
                )
            ),
            [date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1)],
        )
        self.assertTrue(
            recurrence.is_scheduled_date(
                date(2027, 2, 1),
                start_date=start_mid,
                frequency="monthly",
                monthly_day_rule="first",
            )
        )
        self.assertFalse(
            recurrence.is_scheduled_date(
                date(2027, 2, 28),
                start_date=start_mid,
                frequency="monthly",
                monthly_day_rule="first",
            )
        )

        # Last of month starting on Apr 30 still hits May 31, Jun 30, Feb 28/29
        apr_30 = date(2024, 1, 15)
        first_last = recurrence.first_occurrence_on_or_after(
            apr_30,
            target_date=apr_30,
            frequency="monthly",
            monthly_day_rule="last",
        )
        self.assertEqual(first_last, date(2024, 1, 31))
        self.assertEqual(
            list(
                recurrence.iter_due_dates(
                    first_last,
                    as_of_date=date(2024, 6, 30),
                    frequency="monthly",
                    anchor_date=date(2024, 4, 30),
                    monthly_day_rule="last",
                )
            ),
            [
                date(2024, 1, 31),
                date(2024, 2, 29),
                date(2024, 3, 31),
                date(2024, 4, 30),
                date(2024, 5, 31),
                date(2024, 6, 30),
            ],
        )
        self.assertTrue(
            recurrence.is_scheduled_date(
                date(2024, 5, 31),
                start_date=date(2024, 4, 30),
                frequency="monthly",
                monthly_day_rule="last",
            )
        )
        self.assertFalse(
            recurrence.is_scheduled_date(
                date(2024, 5, 30),
                start_date=date(2024, 4, 30),
                frequency="monthly",
                monthly_day_rule="last",
            )
        )
