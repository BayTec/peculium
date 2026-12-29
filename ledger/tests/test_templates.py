from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from ledger import selectors, services
from ledger.invariants import find_invariant_violations
from ledger.models import LedgerEntry, TransactionTemplate

User = get_user_model()


class TransactionTemplateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="alice", password="pw")
        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.groceries = services.create_bucket(bank_account=self.checking, name="Groceries")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")

    def test_external_template_crud_and_execute_with_tweaks(self):
        tpl = services.create_template(
            name="Weekly groceries",
            kind=TransactionTemplate.KIND_EXTERNAL,
            amount=Decimal("-75.50"),
            bucket=self.groceries,
            label="Groceries",
            note="Supermarket",
            actor=self.user,
        )
        self.assertEqual(services.system_total(), Decimal("0.00"))
        self.assertEqual(LedgerEntry.objects.count(), 0)

        # Scheduler must never execute templates
        result = services.run_due_automatic_rules(as_of=date(2030, 1, 1))
        self.assertEqual(result["posted_count"], 0)
        self.assertEqual(LedgerEntry.objects.count(), 0)

        # Execute with defaults
        entry1 = services.execute_template(tpl, date=date(2026, 12, 1), actor=self.user)
        self.assertEqual(entry1.amount, Decimal("-75.50"))
        self.assertEqual(entry1.label, "Groceries")
        self.assertEqual(entry1.note, "Supermarket")
        self.assertEqual(entry1.date, date(2026, 12, 1))

        # Execute with tweaked amount & note without mutating template
        entry2 = services.execute_template(
            tpl,
            amount=Decimal("-92.10"),
            label="Big groceries",
            note="Holiday week",
            date=date(2026, 12, 8),
            actor=self.user,
        )
        tpl.refresh_from_db()
        self.assertEqual(tpl.amount, Decimal("-75.50"))
        self.assertEqual(tpl.label, "Groceries")
        self.assertEqual(tpl.note, "Supermarket")
        self.assertEqual(entry2.amount, Decimal("-92.10"))
        self.assertEqual(services.system_total(), Decimal("-167.60"))

        services.update_template(tpl, name="Groceries run", amount=Decimal("-80.00"), actor=self.user)
        tpl.refresh_from_db()
        self.assertEqual(tpl.name, "Groceries run")
        self.assertEqual(tpl.amount, Decimal("-80.00"))
        self.assertEqual(find_invariant_violations(), [])

        services.delete_template(tpl)
        self.assertEqual(TransactionTemplate.objects.count(), 0)
        self.assertEqual(LedgerEntry.objects.count(), 2)

    def test_transfer_template_preserves_system_total(self):
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("500.00"),
            label="Opening",
            date=date(2026, 12, 1),
        )
        tpl = services.create_template(
            name="Save monthly",
            kind=TransactionTemplate.KIND_TRANSFER,
            amount=Decimal("200.00"),
            source_bucket=self.groceries,
            destination_bucket=self.reserve,
            note="Savings transfer",
            actor=self.user,
        )
        src, dst = services.execute_template(tpl, date=date(2026, 12, 15), actor=self.user)
        self.assertEqual(src.transfer_group, dst.transfer_group)
        self.assertEqual(src.amount, Decimal("-200.00"))
        self.assertEqual(dst.amount, Decimal("200.00"))
        self.assertEqual(src.label, "")
        self.assertEqual(dst.label, "")
        self.assertEqual(services.system_total(), Decimal("500.00"))
        self.assertEqual(services.bucket_balance(self.groceries), Decimal("300.00"))
        self.assertEqual(services.bucket_balance(self.reserve), Decimal("200.00"))
        self.assertEqual(find_invariant_violations(), [])

    def test_template_validation_and_delete_guards(self):
        with self.assertRaises(ValidationError):
            services.create_template(
                name="Bad precision",
                kind="external",
                amount=Decimal("-1.234"),
                bucket=self.groceries,
                label="Test",
            )
        with self.assertRaises(ValidationError):
            services.create_template(
                name="Zero",
                kind="external",
                amount=Decimal("0.00"),
                bucket=self.groceries,
                label="Test",
            )
        with self.assertRaises(ValidationError):
            services.create_template(
                name="Same bucket",
                kind="transfer",
                amount=Decimal("10.00"),
                source_bucket=self.groceries,
                destination_bucket=self.groceries,
            )
        with self.assertRaises(ValidationError):
            services.create_template(
                name="Negative transfer",
                kind="transfer",
                amount=Decimal("-10.00"),
                source_bucket=self.groceries,
                destination_bucket=self.reserve,
            )

        tpl = services.create_template(
            name="Referenced",
            kind="external",
            amount=Decimal("-10.00"),
            bucket=self.groceries,
            label="Coffee",
        )
        self.assertFalse(selectors.can_delete_bucket(self.groceries))
        self.assertFalse(selectors.can_delete_account(self.checking))
        with self.assertRaises(ValidationError):
            services.delete_bucket(self.groceries)
        with self.assertRaises(ValidationError):
            services.delete_account(self.checking)

        services.delete_template(tpl)
        self.assertTrue(selectors.can_delete_bucket(self.groceries))
        self.assertTrue(selectors.can_delete_account(self.checking))

    def test_optional_amount_templates_require_amount_on_execute(self):
        exp_tpl = services.create_template(
            name="Variable groceries",
            kind=TransactionTemplate.KIND_EXTERNAL,
            direction=TransactionTemplate.DIRECTION_EXPENSE,
            bucket=self.groceries,
            label="Groceries",
            actor=self.user,
        )
        inc_tpl = services.create_template(
            name="Variable refund",
            kind=TransactionTemplate.KIND_EXTERNAL,
            direction=TransactionTemplate.DIRECTION_INCOME,
            bucket=self.groceries,
            label="Refund",
            actor=self.user,
        )
        tx_tpl = services.create_template(
            name="Variable transfer",
            kind=TransactionTemplate.KIND_TRANSFER,
            source_bucket=self.groceries,
            destination_bucket=self.reserve,
            actor=self.user,
        )
        self.assertIsNone(exp_tpl.amount)
        self.assertEqual(exp_tpl.direction, "expense")
        self.assertIsNone(inc_tpl.amount)
        self.assertEqual(inc_tpl.direction, "income")
        self.assertIsNone(tx_tpl.amount)
        self.assertEqual(tx_tpl.direction, "")
        self.assertEqual(find_invariant_violations(), [])

        # Execute without amount fails cleanly
        with self.assertRaises(ValidationError):
            services.execute_template(exp_tpl, date=date(2026, 12, 1), actor=self.user)
        with self.assertRaises(ValidationError):
            services.execute_template(tx_tpl, date=date(2026, 12, 1), actor=self.user)

        # Execute with amount succeeds and leaves template amount None
        entry = services.execute_template(
            exp_tpl,
            amount=Decimal("-42.50"),
            date=date(2026, 12, 1),
            actor=self.user,
        )
        self.assertEqual(entry.amount, Decimal("-42.50"))
        exp_tpl.refresh_from_db()
        self.assertIsNone(exp_tpl.amount)
        self.assertEqual(exp_tpl.direction, "expense")

        src, dst = services.execute_template(
            tx_tpl,
            amount=Decimal("25.00"),
            date=date(2026, 12, 2),
            actor=self.user,
        )
        self.assertEqual(src.amount, Decimal("-25.00"))
        self.assertEqual(dst.amount, Decimal("25.00"))
        tx_tpl.refresh_from_db()
        self.assertIsNone(tx_tpl.amount)

        # Direction/amount sign mismatch rejected
        with self.assertRaises(ValidationError):
            services.create_template(
                name="Bad sign",
                kind=TransactionTemplate.KIND_EXTERNAL,
                direction=TransactionTemplate.DIRECTION_EXPENSE,
                amount=Decimal("10.00"),
                bucket=self.groceries,
                label="Mismatch",
            )
        with self.assertRaises(ValidationError):
            services.create_template(
                name="Bad income sign",
                kind=TransactionTemplate.KIND_EXTERNAL,
                direction=TransactionTemplate.DIRECTION_INCOME,
                amount=Decimal("-10.00"),
                bucket=self.groceries,
                label="Mismatch",
            )
        self.assertEqual(find_invariant_violations(), [])
