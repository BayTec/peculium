import csv
import io
import json
import zipfile
from datetime import date, datetime, timezone as datetime_timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from ledger import exports, services
from ledger.models import RecurringRule, TransactionTemplate

User = get_user_model()


def _assert_no_floats(value, path="$"):
    if isinstance(value, float):
        raise AssertionError(f"Unexpected float at {path}: {value!r}")
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_no_floats(item, f"{path}.{key}")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _assert_no_floats(item, f"{path}[{idx}]")


class LedgerExportsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("alice", "alice@example.com", "StrongPass!2026")
        self.member = User.objects.create_user("bob", "bob@example.com", "StrongPass!2026")
        services.set_display_timezone("Europe/Berlin")

        self.checking = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.old_acct = services.create_account(name="Old Bank")
        services.archive_account(self.old_acct)

        self.groceries = services.create_bucket(bank_account=self.checking, name="Groceries")
        self.fun = services.create_bucket(bank_account=self.checking, name="Fun")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")
        self.old_bucket = services.create_bucket(bank_account=self.old_acct, name="Legacy")

        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("100.00"),
            label="Income",
            date=date(2026, 12, 1),
            actor=self.admin,
        )
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-54.44"),
            label="Groceries",
            note="Weekly shop",
            date=date(2026, 12, 2),
            actor=self.member,
        )
        services.record_external_entry(
            bucket=self.old_bucket,
            amount=Decimal("-10.50"),
            label="Legacy fee",
            date=date(2026, 11, 15),
            actor=self.admin,
        )
        services.archive_bucket(self.old_bucket)

        # Same-account and cross-account transfers.
        self.same_tx_group = services.transfer_between_buckets(
            source=self.groceries,
            destination=self.fun,
            amount=Decimal("10.00"),
            date=date(2026, 12, 3),
            note="Allowance",
            actor=self.admin,
        )[0].transfer_group
        self.cross_tx_group = services.transfer_between_buckets(
            source=self.groceries,
            destination=self.reserve,
            amount=Decimal("25.50"),
            date=date(2026, 12, 4),
            note="Save",
            actor=self.member,
        )[0].transfer_group

        services.record_bank_balance_snapshot(
            account=self.checking,
            actual_balance=Decimal("45.00"),
            taken_at=datetime(2026, 12, 5, 23, 30, tzinfo=datetime_timezone.utc),
            note="Midnight check",
            actor=self.admin,
        )

        # Fixed and variable-amount templates.
        services.create_template(
            name="Fixed coffee",
            kind=TransactionTemplate.KIND_EXTERNAL,
            direction=TransactionTemplate.DIRECTION_EXPENSE,
            amount=Decimal("-3.50"),
            bucket=self.fun,
            label="Coffee",
            actor=self.admin,
        )
        services.create_template(
            name="Variable groceries",
            kind=TransactionTemplate.KIND_EXTERNAL,
            direction=TransactionTemplate.DIRECTION_EXPENSE,
            amount=None,
            bucket=self.groceries,
            label="Groceries",
            actor=self.member,
        )

        # Manual and automatic recurring rules + posted & skipped occurrences.
        self.manual_rule = services.create_recurring_rule(
            name="Monthly rent",
            kind=TransactionTemplate.KIND_EXTERNAL,
            amount=Decimal("-500.00"),
            bucket=self.groceries,
            label="Rent",
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2026, 12, 1),
            posting_mode=RecurringRule.MODE_MANUAL,
            actor=self.admin,
        )
        services.skip_recurring_occurrence(
            self.manual_rule,
            scheduled_date=date(2026, 12, 1),
            actor=self.admin,
        )
        self.auto_rule = services.create_recurring_rule(
            name="Auto reserve",
            kind=TransactionTemplate.KIND_TRANSFER,
            amount=Decimal("5.00"),
            source_bucket=self.groceries,
            destination_bucket=self.reserve,
            frequency=RecurringRule.FREQUENCY_MONTHLY,
            start_date=date(2026, 12, 1),
            posting_mode=RecurringRule.MODE_AUTOMATIC,
            actor=self.admin,
        )
        services.post_recurring_occurrence(
            self.auto_rule,
            scheduled_date=date(2026, 12, 1),
            trigger=RecurringRule.MODE_AUTOMATIC,
            actor=None,
        )

    def test_json_export_preserves_decimals_utc_links_archives_and_excludes_secrets(self):
        raw = exports.export_ledger_json_bytes(app_version="1.0.0")
        text = raw.decode("utf-8")
        self.assertNotIn("pbkdf2_", text)
        self.assertNotIn("StrongPass", text)
        self.assertNotIn("alice@example.com", text)

        payload = json.loads(text)
        _assert_no_floats(payload)

        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["app_version"], "1.0.0")
        self.assertEqual(payload["currency"], "EUR")
        self.assertEqual(payload["display_timezone"], "Europe/Berlin")
        self.assertTrue(payload["exported_at_utc"].endswith("Z"))
        self.assertEqual(payload["summary"]["system_total_eur"], "35.06")

        # Includes archived account & bucket.
        account_names = {acct["name"]: acct for acct in payload["bank_accounts"]}
        self.assertTrue(account_names["Old Bank"]["archived"])
        self.assertEqual(account_names["Old Bank"]["calculated_balance_eur"], "-10.50")
        self.assertEqual(account_names["Checking"]["latest_actual_balance_eur"], "45.00")
        self.assertEqual(account_names["Checking"]["gap_eur"], "29.94")

        # UTC instant unchanged even though display timezone is Europe/Berlin (UTC+1).
        self.assertEqual(len(payload["snapshots"]), 1)
        self.assertEqual(payload["snapshots"][0]["taken_at_utc"], "2026-12-05T23:30:00Z")
        self.assertEqual(payload["snapshots"][0]["actual_balance_eur"], "45.00")

        # Transfer links preserved with paired legs.
        cross_legs = [
            entry
            for entry in payload["entries"]
            if entry["transfer_group"] == str(self.cross_tx_group)
        ]
        self.assertEqual(len(cross_legs), 2)
        self.assertEqual(sorted(leg["amount_eur"] for leg in cross_legs), ["-25.50", "25.50"])

        # Variable-amount template preserved with null amount_eur and direction.
        tpl_by_name = {tpl["name"]: tpl for tpl in payload["templates"]}
        self.assertEqual(tpl_by_name["Fixed coffee"]["amount_eur"], "-3.50")
        self.assertIsNone(tpl_by_name["Variable groceries"]["amount_eur"])
        self.assertEqual(tpl_by_name["Variable groceries"]["direction"], "expense")

        # Recurring rules and occurrences exported.
        self.assertEqual(len(payload["recurring_rules"]), 2)
        self.assertEqual(len(payload["recurring_occurrences"]), 2)
        statuses = {occ["status"] for occ in payload["recurring_occurrences"]}
        self.assertEqual(statuses, {"posted", "skipped"})

    def test_csv_exports_and_bundle_zip(self):
        entries_rows = list(csv.DictReader(io.StringIO(exports.export_entries_csv())))
        self.assertEqual(len(entries_rows), 9)

        income_row = next(r for r in entries_rows if r["label"] == "Income")
        self.assertEqual(income_row["amount_eur"], "100.00")
        self.assertEqual(income_row["kind"], "external")
        self.assertEqual(income_row["counterparty_account"], "")

        cross_rows = [
            r for r in entries_rows if r["transfer_group"] == str(self.cross_tx_group)
        ]
        self.assertEqual(len(cross_rows), 2)
        out_leg = next(r for r in cross_rows if r["amount_eur"] == "-25.50")
        self.assertEqual(out_leg["counterparty_account"], "Savings")
        self.assertEqual(out_leg["counterparty_bucket"], "Reserve")
        self.assertEqual(out_leg["label"], "")

        snap_rows = list(csv.DictReader(io.StringIO(exports.export_snapshots_csv())))
        self.assertEqual(len(snap_rows), 1)
        self.assertEqual(snap_rows[0]["actual_balance_eur"], "45.00")
        self.assertEqual(snap_rows[0]["taken_at_utc"], "2026-12-05T23:30:00Z")

        bundle_bytes = exports.export_csv_bundle_zip()
        with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
            expected_files = {
                "accounts.csv",
                "buckets.csv",
                "entries.csv",
                "snapshots.csv",
                "templates.csv",
                "recurring_rules.csv",
                "recurring_occurrences.csv",
            }
            self.assertEqual(set(zf.namelist()), expected_files)
            for name in expected_files:
                text = zf.read(name).decode("utf-8")
                rows = list(csv.reader(io.StringIO(text)))
                self.assertGreaterEqual(len(rows), 2, f"{name} should have header and data rows")

    def test_exports_avoid_negative_zero_from_sqlite_float_sum(self):
        zero_account = services.create_account(name="Zero Float Bank")
        zero_bucket = services.create_bucket(bank_account=zero_account, name="Housing")
        services.record_external_entry(
            bucket=zero_bucket, amount=Decimal("1153.57"), label="Seed", actor=self.admin
        )
        services.record_external_entry(
            bucket=zero_bucket, amount=Decimal("-1100.00"), label="Rent", actor=self.admin
        )
        services.record_external_entry(
            bucket=zero_bucket, amount=Decimal("-53.57"), label="Utilities", actor=self.admin
        )

        payload = exports.export_ledger_json_payload()
        self.assertEqual(payload["app_version"], "1.0.1")

        acct_payload = next(
            a for a in payload["bank_accounts"] if a["id"] == zero_account.pk
        )
        bucket_payload = next(
            b for b in payload["buckets"] if b["id"] == zero_bucket.pk
        )
        self.assertEqual(acct_payload["calculated_balance_eur"], "0.00")
        self.assertEqual(bucket_payload["balance_eur"], "0.00")

        accounts_csv = list(csv.DictReader(io.StringIO(exports.export_accounts_csv())))
        acct_row = next(r for r in accounts_csv if r["id"] == str(zero_account.pk))
        self.assertEqual(acct_row["calculated_balance_eur"], "0.00")

        buckets_csv = list(csv.DictReader(io.StringIO(exports.export_buckets_csv())))
        bucket_row = next(r for r in buckets_csv if r["id"] == str(zero_bucket.pk))
        self.assertEqual(bucket_row["balance_eur"], "0.00")
