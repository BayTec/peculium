from datetime import date
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase

from ledger import selectors, services
from ledger.invariants import find_invariant_violations
from ledger.models import (
    LedgerEntry,
    RecurringOccurrence,
    RecurringRule,
)

User = get_user_model()


class RecurringRuleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="alice", password="pw")
        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.main = services.create_bucket(bank_account=self.checking, name="Main")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")

    def test_manual_rule_due_list_post_skip_and_idempotency(self):
        rule = services.create_recurring_rule(
            name="Rent",
            kind=RecurringRule.KIND_EXTERNAL,
            amount=Decimal("-1200.00"),
            bucket=self.main,
            label="Rent",
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2025, 1, 31),
            posting_mode=RecurringRule.MODE_MANUAL,
            actor=self.user,
        )
        due = selectors.due_manual_occurrences(as_of_date=date(2025, 3, 31))
        self.assertEqual(
            [item["scheduled_date"] for item in due],
            [date(2025, 1, 31), date(2025, 2, 28), date(2025, 3, 31)],
        )
        self.assertEqual(selectors.due_manual_count(as_of_date=date(2025, 3, 31)), 3)

        # Post Jan 31
        occ1, created1 = services.post_recurring_occurrence(
            rule,
            scheduled_date=date(2025, 1, 31),
            trigger=RecurringOccurrence.TRIGGER_MANUAL,
            actor=self.user,
        )
        self.assertTrue(created1)
        self.assertEqual(occ1.ledger_entry.amount, Decimal("-1200.00"))
        self.assertEqual(occ1.ledger_entry.date, date(2025, 1, 31))

        # Retry posting Jan 31 -> idempotent, no duplicate entry
        occ1_retry, created_retry = services.post_recurring_occurrence(
            rule,
            scheduled_date=date(2025, 1, 31),
            trigger=RecurringOccurrence.TRIGGER_MANUAL,
            actor=self.user,
        )
        self.assertFalse(created_retry)
        self.assertEqual(occ1_retry.pk, occ1.pk)
        self.assertEqual(LedgerEntry.objects.count(), 1)

        # Skip Feb 28 -> leaves Mar 31 intact, creates no ledger entry
        skip_occ, skip_created = services.skip_recurring_occurrence(
            rule,
            scheduled_date=date(2025, 2, 28),
            actor=self.user,
        )
        self.assertTrue(skip_created)
        self.assertIsNone(skip_occ.ledger_entry)
        self.assertEqual(LedgerEntry.objects.count(), 1)
        rule.refresh_from_db()
        self.assertEqual(rule.next_run_date, date(2025, 3, 31))

        # Repeat skip -> idempotent
        _, skip_retry = services.skip_recurring_occurrence(
            rule,
            scheduled_date=date(2025, 2, 28),
            actor=self.user,
        )
        self.assertFalse(skip_retry)

        # Conflicting post on skipped date & skip on posted date fail cleanly
        with self.assertRaises(ValidationError):
            services.post_recurring_occurrence(rule, scheduled_date=date(2025, 2, 28))
        with self.assertRaises(ValidationError):
            services.skip_recurring_occurrence(rule, scheduled_date=date(2025, 1, 31))

        # Invalid off-schedule date rejected
        with self.assertRaises(ValidationError):
            services.post_recurring_occurrence(rule, scheduled_date=date(2025, 3, 15))

        self.assertEqual(find_invariant_violations(), [])

    def test_automatic_scheduler_catch_up_and_transfer_rule(self):
        services.record_external_entry(
            bucket=self.main,
            amount=Decimal("2000.00"),
            label="Opening",
            date=date(2024, 1, 1),
        )
        salary = services.create_recurring_rule(
            name="Salary",
            kind=RecurringRule.KIND_EXTERNAL,
            amount=Decimal("3000.00"),
            bucket=self.main,
            label="Salary",
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2025, 1, 31),
            posting_mode=RecurringRule.MODE_AUTOMATIC,
        )
        transfer = services.create_recurring_rule(
            name="Monthly savings",
            kind=RecurringRule.KIND_TRANSFER,
            amount=Decimal("500.00"),
            source_bucket=self.main,
            destination_bucket=self.reserve,
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2025, 1, 31),
            end_date=date(2025, 2, 28),
            posting_mode=RecurringRule.MODE_AUTOMATIC,
        )
        manual = services.create_recurring_rule(
            name="Manual bill",
            kind=RecurringRule.KIND_EXTERNAL,
            amount=Decimal("-50.00"),
            bucket=self.main,
            label="Bill",
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2025, 1, 31),
            posting_mode=RecurringRule.MODE_MANUAL,
        )

        # First catch-up run posts 3 salary occurrences and 2 transfer occurrences
        result = services.run_due_automatic_rules(as_of=date(2025, 3, 31))
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["posted_count"], 5)

        salary.refresh_from_db()
        transfer.refresh_from_db()
        manual.refresh_from_db()
        self.assertEqual(salary.next_run_date, date(2025, 4, 30))
        self.assertIsNone(transfer.next_run_date)  # completed past end_date
        self.assertEqual(manual.next_run_date, date(2025, 1, 31))  # manual untouched

        # Balances reflect exact totals (transfer preserves system_total)
        self.assertEqual(services.system_total(), Decimal("11000.00"))
        self.assertEqual(services.bucket_balance(self.reserve), Decimal("1000.00"))
        self.assertEqual(services.bucket_balance(self.main), Decimal("10000.00"))

        # Second run is completely idempotent
        second = services.run_due_automatic_rules(as_of=date(2025, 3, 31))
        self.assertEqual(second["posted_count"], 0)
        self.assertEqual(services.system_total(), Decimal("11000.00"))

        # Management command works with --as-of
        out = StringIO()
        call_command("run_recurring_scheduler", "--as-of", "2025-04-30", stdout=out)
        self.assertIn("Posted 1", out.getvalue())
        self.assertEqual(services.system_total(), Decimal("14000.00"))
        self.assertEqual(find_invariant_violations(), [])

    def test_simulated_concurrent_integrity_error_returns_idempotently(self):
        rule = services.create_recurring_rule(
            name="Concurrent test",
            kind=RecurringRule.KIND_EXTERNAL,
            amount=Decimal("-25.00"),
            bucket=self.main,
            label="Sub",
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2026, 1, 1),
            posting_mode=RecurringRule.MODE_AUTOMATIC,
        )
        # Pre-create competing occurrence to mimic race loser after IntegrityError
        existing = RecurringOccurrence.objects.create(
            rule=rule,
            scheduled_date=date(2026, 1, 1),
            status=RecurringOccurrence.STATUS_POSTED,
            trigger=RecurringOccurrence.TRIGGER_AUTOMATIC,
        )
        orig_filter = RecurringOccurrence.objects.filter

        def hide_initial(*args, **kwargs):
            # Hide the row on the pre-check inside post_recurring_occurrence so create() runs.
            if kwargs.get("scheduled_date") == date(2026, 1, 1) and kwargs.get("rule") == rule:
                return orig_filter(pk=-1)
            return orig_filter(*args, **kwargs)

        with patch.object(RecurringOccurrence.objects, "filter", side_effect=hide_initial):
            occ, created = services.post_recurring_occurrence(
                rule,
                scheduled_date=date(2026, 1, 1),
                trigger=RecurringOccurrence.TRIGGER_AUTOMATIC,
            )

        self.assertFalse(created)
        self.assertEqual(occ.pk, existing.pk)
        self.assertEqual(LedgerEntry.objects.count(), 0)

    def test_edits_affect_future_runs_only_and_deleted_entry_not_reposted(self):
        rule = services.create_recurring_rule(
            name="Internet",
            kind=RecurringRule.KIND_EXTERNAL,
            amount=Decimal("-40.00"),
            bucket=self.main,
            label="Internet",
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2026, 1, 1),
            posting_mode=RecurringRule.MODE_AUTOMATIC,
        )
        occ1, _ = services.post_recurring_occurrence(
            rule,
            scheduled_date=date(2026, 1, 1),
            trigger=RecurringOccurrence.TRIGGER_AUTOMATIC,
        )
        posted_entry = occ1.ledger_entry

        # Edit rule amount & label: already-posted entry stays unchanged
        services.update_recurring_rule(
            rule,
            amount=Decimal("-55.00"),
            label="Fiber Internet",
            actor=self.user,
        )
        posted_entry.refresh_from_db()
        self.assertEqual(posted_entry.amount, Decimal("-40.00"))
        self.assertEqual(posted_entry.label, "Internet")

        # Next occurrence gets the new values
        occ2, _ = services.post_recurring_occurrence(
            rule,
            scheduled_date=date(2026, 2, 1),
            trigger=RecurringOccurrence.TRIGGER_AUTOMATIC,
        )
        self.assertEqual(occ2.ledger_entry.amount, Decimal("-55.00"))
        self.assertEqual(occ2.ledger_entry.label, "Fiber Internet")

        # User deletes posted entry directly; scheduler must NOT repost 2026-01-01
        services.delete_external_entry(posted_entry)
        res = services.run_due_automatic_rules(as_of=date(2026, 2, 1))
        self.assertEqual(res["posted_count"], 0)
        self.assertEqual(LedgerEntry.objects.count(), 1)
        detail = selectors.recurring_rule_detail(rule, as_of_date=date(2026, 2, 1))
        jan_row = next(r for r in detail["history"] if r["occurrence"].scheduled_date == date(2026, 1, 1))
        self.assertFalse(jan_row["link_exists"])

    def test_pause_resume_and_delete_rule_keeps_posted_entries(self):
        rule = services.create_recurring_rule(
            name="Gym",
            kind=RecurringRule.KIND_EXTERNAL,
            amount=Decimal("-30.00"),
            bucket=self.main,
            label="Gym",
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2026, 1, 1),
            posting_mode=RecurringRule.MODE_AUTOMATIC,
        )
        services.pause_recurring_rule(rule, actor=self.user)
        self.assertEqual(services.run_due_automatic_rules(as_of=date(2026, 2, 1))["posted_count"], 0)

        services.resume_recurring_rule(rule, actor=self.user)
        self.assertEqual(services.run_due_automatic_rules(as_of=date(2026, 1, 1))["posted_count"], 1)
        self.assertEqual(LedgerEntry.objects.count(), 1)

        services.delete_recurring_rule(rule)
        self.assertEqual(RecurringRule.objects.count(), 0)
        self.assertEqual(RecurringOccurrence.objects.count(), 0)
        self.assertEqual(LedgerEntry.objects.count(), 1)

    def test_audit_invariants_detects_bad_occurrence_and_rule(self):
        rule = services.create_recurring_rule(
            name="Valid",
            kind=RecurringRule.KIND_EXTERNAL,
            amount=Decimal("-10.00"),
            bucket=self.main,
            label="Sub",
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2026, 1, 1),
        )
        entry = services.record_external_entry(
            bucket=self.main,
            amount=Decimal("-10.00"),
            label="Sub",
            date=date(2026, 1, 1),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                RecurringOccurrence.objects.create(
                    rule=rule,
                    scheduled_date=date(2026, 1, 1),
                    status=RecurringOccurrence.STATUS_SKIPPED,
                    trigger=RecurringOccurrence.TRIGGER_MANUAL,
                    ledger_entry=entry,
                )

        bad_occ = RecurringOccurrence(
            pk=99,
            rule=rule,
            scheduled_date=date(2026, 1, 1),
            status=RecurringOccurrence.STATUS_SKIPPED,
            trigger=RecurringOccurrence.TRIGGER_MANUAL,
            ledger_entry=entry,
        )
        with patch("ledger.invariants.RecurringOccurrence.objects.select_related") as mock_sr:
            mock_sr.return_value.order_by.return_value = [bad_occ]
            violations = find_invariant_violations()
        self.assertTrue(any("skipped occurrence" in v.lower() for v in violations))

    def test_monthly_first_and_last_of_month_rules(self):
        # Start mid-month with 'first' schedules on next 1st of month
        first_rule = services.create_recurring_rule(
            name="Rent (1st)",
            kind=RecurringRule.KIND_EXTERNAL,
            amount=Decimal("-1000.00"),
            bucket=self.main,
            label="Rent",
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            monthly_day_rule=RecurringRule.MONTHLY_DAY_FIRST,
            start_date=date(2026, 1, 15),
            posting_mode=RecurringRule.MODE_AUTOMATIC,
        )
        self.assertEqual(first_rule.next_run_date, date(2026, 2, 1))

        # Start on Apr 30 with 'last' still posts May 31 & Jun 30
        last_rule = services.create_recurring_rule(
            name="Savings (last)",
            kind=RecurringRule.KIND_TRANSFER,
            amount=Decimal("250.00"),
            source_bucket=self.main,
            destination_bucket=self.reserve,
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            monthly_day_rule=RecurringRule.MONTHLY_DAY_LAST,
            start_date=date(2026, 4, 30),
            posting_mode=RecurringRule.MODE_AUTOMATIC,
        )
        self.assertEqual(last_rule.next_run_date, date(2026, 4, 30))

        # Non-matching end_date range rejected cleanly
        with self.assertRaises(ValidationError):
            services.create_recurring_rule(
                name="Impossible range",
                kind=RecurringRule.KIND_EXTERNAL,
                amount=Decimal("-10.00"),
                bucket=self.main,
                label="None",
                frequency=RecurringRule.FREQUENCY_MONTHLY,
                monthly_day_rule=RecurringRule.MONTHLY_DAY_FIRST,
                start_date=date(2026, 1, 15),
                end_date=date(2026, 1, 25),
            )

        res = services.run_due_automatic_rules(as_of=date(2026, 6, 30))
        self.assertEqual(res["errors"], [])
        first_dates = list(
            RecurringOccurrence.objects.filter(rule=first_rule)
            .order_by("scheduled_date")
            .values_list("scheduled_date", flat=True)
        )
        last_dates = list(
            RecurringOccurrence.objects.filter(rule=last_rule)
            .order_by("scheduled_date")
            .values_list("scheduled_date", flat=True)
        )
        self.assertEqual(
            first_dates,
            [
                date(2026, 2, 1),
                date(2026, 3, 1),
                date(2026, 4, 1),
                date(2026, 5, 1),
                date(2026, 6, 1),
            ],
        )
        self.assertEqual(
            last_dates,
            [
                date(2026, 4, 30),
                date(2026, 5, 31),
                date(2026, 6, 30),
            ],
        )

        # Switching frequency to weekly resets monthly_day_rule to anchor
        services.update_recurring_rule(
            first_rule,
            frequency=RecurringRule.FREQUENCY_WEEKLY,
            actor=self.user,
        )
        first_rule.refresh_from_db()
        self.assertEqual(first_rule.monthly_day_rule, RecurringRule.MONTHLY_DAY_ANCHOR)
        self.assertEqual(find_invariant_violations(), [])
