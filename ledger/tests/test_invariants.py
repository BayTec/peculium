from decimal import Decimal
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction
from django.test import TestCase

from ledger import services
from ledger.invariants import find_invariant_violations
from ledger.models import ActualBankBalanceSnapshot, BankAccount, Bucket, LedgerEntry


class InvariantAuditTests(TestCase):
    def test_audit_detects_unbalanced_direct_orm_transfer_group(self):
        account = BankAccount.objects.create(name="Everyday", currency="EUR")
        b1 = Bucket.objects.create(name="Source", bank_account=account)
        b2 = Bucket.objects.create(name="Dest", bank_account=account)
        group = uuid4()
        LedgerEntry.objects.create(bucket=b1, amount=Decimal("-10.00"), transfer_group=group)
        LedgerEntry.objects.create(bucket=b2, amount=Decimal("9.00"), transfer_group=group)

        with self.assertRaises(CommandError) as raised:
            call_command("audit_invariants", stdout=StringIO(), stderr=StringIO())

        self.assertIn("unbalanced", str(raised.exception).lower())

    def test_audit_detects_single_leg_transfer_group(self):
        account = BankAccount.objects.create(name="Everyday", currency="EUR")
        bucket = Bucket.objects.create(name="Source", bank_account=account)
        LedgerEntry.objects.create(
            bucket=bucket,
            amount=Decimal("-10.00"),
            transfer_group=uuid4(),
        )

        with self.assertRaises(CommandError) as raised:
            call_command("audit_invariants", stdout=StringIO(), stderr=StringIO())

        self.assertIn("1 legs", str(raised.exception).lower())

    def test_audit_detects_same_bucket_transfer_group(self):
        account = BankAccount.objects.create(name="Everyday", currency="EUR")
        bucket = Bucket.objects.create(name="Source", bank_account=account)
        group = uuid4()
        LedgerEntry.objects.create(bucket=bucket, amount=Decimal("-10.00"), transfer_group=group)
        LedgerEntry.objects.create(bucket=bucket, amount=Decimal("10.00"), transfer_group=group)

        with self.assertRaises(CommandError) as raised:
            call_command("audit_invariants", stdout=StringIO(), stderr=StringIO())

        self.assertIn("same bucket", str(raised.exception).lower())

    def test_audit_accepts_valid_ledger_with_external_and_transfer(self):
        account = services.create_account(name="Everyday")
        b1 = services.create_bucket(bank_account=account, name="Income")
        b2 = services.create_bucket(bank_account=account, name="Groceries")
        services.record_external_entry(bucket=b1, amount=Decimal("100.00"), label="Salary")
        services.transfer_between_buckets(source=b1, destination=b2, amount=Decimal("40.00"))
        output = StringIO()

        call_command("audit_invariants", stdout=output)

        self.assertIn("OK", output.getvalue())

    def test_sqlite_precision_limit_is_not_claimed_as_db_enforcement(self):
        account = services.create_account(name="Everyday")
        bucket = services.create_bucket(bank_account=account, name="Main")
        entry = LedgerEntry.objects.create(
            bucket=bucket,
            amount=Decimal("1.001"),
            label="Direct ORM",
        )
        entry.refresh_from_db()

        self.assertEqual(entry.amount, Decimal("1.00"))
        with self.assertRaises(ValidationError):
            services.record_external_entry(
                bucket=bucket,
                amount=Decimal("1.001"),
                label="Service rejected",
            )
        self.assertEqual(LedgerEntry.objects.count(), 1)

    def test_audit_accepts_valid_snapshots_including_zero_and_negative(self):
        account = services.create_account(name="Everyday")
        services.record_bank_balance_snapshot(account=account, actual_balance=Decimal("100.00"))
        services.record_bank_balance_snapshot(account=account, actual_balance=Decimal("0.00"))
        services.record_bank_balance_snapshot(account=account, actual_balance=Decimal("-25.50"))
        output = StringIO()

        call_command("audit_invariants", stdout=output)

        self.assertIn("OK", output.getvalue())

    def test_audit_detects_snapshot_currency_mismatch_and_invalid_currency(self):
        account = BankAccount.objects.create(name="Everyday", currency="EUR")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ActualBankBalanceSnapshot.objects.create(
                    bank_account=account,
                    actual_balance=Decimal("10.00"),
                    currency="USD",
                )

        bad_currency_snap = ActualBankBalanceSnapshot(
            pk=1,
            bank_account=account,
            actual_balance=Decimal("10.00"),
            currency="USD",
        )
        with patch(
            "ledger.invariants.ActualBankBalanceSnapshot.objects.select_related"
        ) as mock_sr:
            mock_sr.return_value.order_by.return_value = [bad_currency_snap]
            violations = find_invariant_violations()
        self.assertTrue(any("snapshot 1" in v.lower() and "eur" in v.lower() for v in violations))

        other_account = BankAccount(pk=2, name="Foreign", currency="USD")
        mismatch_snap = ActualBankBalanceSnapshot(
            pk=2,
            bank_account=other_account,
            actual_balance=Decimal("10.00"),
            currency="EUR",
        )
        with patch(
            "ledger.invariants.ActualBankBalanceSnapshot.objects.select_related"
        ) as mock_sr:
            mock_sr.return_value.order_by.return_value = [mismatch_snap]
            violations = find_invariant_violations()
        self.assertTrue(any("snapshot 2" in v.lower() for v in violations))

        # Test explicit currency mismatch branch when both pass validate_currency (e.g. if future currency added).
        eur_account = BankAccount(pk=3, name="Euro", currency="EUR")
        gbp_snap = ActualBankBalanceSnapshot(
            pk=3,
            bank_account=eur_account,
            actual_balance=Decimal("10.00"),
            currency="GBP",
        )
        with (
            patch(
                "ledger.invariants.ActualBankBalanceSnapshot.objects.select_related"
            ) as mock_sr,
            patch(
                "ledger.invariants.validate_currency",
                side_effect=lambda c, **kw: c,
            ),
        ):
            mock_sr.return_value.order_by.return_value = [gbp_snap]
            violations = find_invariant_violations()
        self.assertTrue(
            any("snapshot 3" in v.lower() and "does not match" in v.lower() for v in violations)
        )
