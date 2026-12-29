import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timezone as datetime_timezone
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from ledger.backups import (
    BackupError,
    create_sqlite_backup,
    restore_sqlite_backup,
    verify_sqlite_file,
)


def _run_manage(args, *, data_dir):
    env = os.environ.copy()
    env["PECULIUM_DATA_DIR"] = str(data_dir)
    env["SECRET_KEY"] = "test-only-backup-secret-key"
    env["DEBUG"] = "false"
    return subprocess.run(
        [sys.executable, str(Path(settings.BASE_DIR) / "manage.py"), *args],
        cwd=str(settings.BASE_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _seed_database(data_dir):
    script = """
from datetime import date, datetime, timezone
from decimal import Decimal
from django.contrib.auth import get_user_model
from ledger import services
from ledger.models import RecurringRule, TransactionTemplate

User = get_user_model()
admin = User.objects.create_superuser("admin", "", "StrongPass!2026")
checking = services.create_account(name="Checking")
savings = services.create_account(name="Savings")
groceries = services.create_bucket(bank_account=checking, name="Groceries")
rent = services.create_bucket(bank_account=checking, name="Rent")
reserve = services.create_bucket(bank_account=savings, name="Reserve")

services.record_external_entry(
    bucket=groceries, amount=Decimal("1000.00"), label="Salary", date=date(2026, 12, 1), actor=admin
)
services.record_external_entry(
    bucket=groceries, amount=Decimal("-54.44"), label="Supermarket", date=date(2026, 12, 2), actor=admin
)
services.transfer_between_buckets(
    source=groceries, destination=reserve, amount=Decimal("250.50"), date=date(2026, 12, 3), actor=admin
)
services.record_bank_balance_snapshot(
    account=checking,
    actual_balance=Decimal("695.06"),
    taken_at=datetime(2026, 12, 4, 8, 30, tzinfo=timezone.utc),
    note="Bank statement",
    actor=admin,
)
services.create_template(
    name="Routine groceries",
    kind=TransactionTemplate.KIND_EXTERNAL,
    direction=TransactionTemplate.DIRECTION_EXPENSE,
    amount=None,
    bucket=groceries,
    label="Groceries",
    actor=admin,
)
rule = services.create_recurring_rule(
    name="Monthly rent",
    kind=TransactionTemplate.KIND_EXTERNAL,
    amount=Decimal("-500.00"),
    bucket=rent,
    label="Rent",
    frequency=RecurringRule.FREQUENCY_MONTHLY,
    start_date=date(2026, 12, 1),
    posting_mode=RecurringRule.MODE_MANUAL,
    actor=admin,
)
services.skip_recurring_occurrence(rule, scheduled_date=date(2026, 12, 1), actor=admin)
"""
    result = _run_manage(["shell", "-c", script], data_dir=data_dir)
    if result.returncode != 0:
        raise AssertionError(f"Seed failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}")


class SqliteBackupAndRestoreTests(SimpleTestCase):
    def test_online_backup_captures_wal_writes_and_sets_0600_permissions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir)
            mig = _run_manage(["migrate", "--noinput"], data_dir=data_dir)
            self.assertEqual(mig.returncode, 0, mig.stderr)
            _seed_database(data_dir)

            db_path = data_dir / "db.sqlite3"
            # Hold an active WAL-mode connection with uncommitted-checkpoint data.
            live_conn = sqlite3.connect(str(db_path), timeout=20.0)
            try:
                live_conn.execute("PRAGMA journal_mode=WAL")
                live_conn.execute(
                    "UPDATE ledger_bankaccount SET name = 'Checking WAL' WHERE name = 'Checking'"
                )
                live_conn.commit()

                backup_dir = data_dir / "backups"
                result = create_sqlite_backup(
                    backup_dir=backup_dir,
                    source_path=db_path,
                    verify=True,
                )
            finally:
                live_conn.close()

            backup_path = result["path"]
            self.assertTrue(backup_path.exists())
            self.assertTrue(result["verified"])
            self.assertGreater(result["size_bytes"], 0)
            self.assertEqual(stat.S_IMODE(backup_path.stat().st_mode), 0o600)
            verify_sqlite_file(backup_path, require_tables=True)

            # Verify the WAL-committed change is present in the standalone backup.
            bconn = sqlite3.connect(str(backup_path))
            try:
                names = {
                    row[0]
                    for row in bconn.execute("SELECT name FROM ledger_bankaccount").fetchall()
                }
            finally:
                bconn.close()
            self.assertIn("Checking WAL", names)

    def test_retention_pruning_and_validation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir)
            mig = _run_manage(["migrate", "--noinput"], data_dir=data_dir)
            self.assertEqual(mig.returncode, 0, mig.stderr)
            db_path = data_dir / "db.sqlite3"
            backup_dir = data_dir / "backups"

            for bad_retain in (0, -1, True):
                with self.assertRaises(BackupError):
                    create_sqlite_backup(
                        backup_dir=backup_dir,
                        source_path=db_path,
                        retain=bad_retain,
                    )

            first = create_sqlite_backup(backup_dir=backup_dir, source_path=db_path)
            time.sleep(0.02)
            second = create_sqlite_backup(backup_dir=backup_dir, source_path=db_path)
            time.sleep(0.02)
            third = create_sqlite_backup(
                backup_dir=backup_dir,
                source_path=db_path,
                retain=2,
            )

            self.assertEqual(len(third["pruned"]), 1)
            self.assertEqual(third["pruned"][0], first["path"])
            self.assertFalse(first["path"].exists())
            self.assertTrue(second["path"].exists())
            self.assertTrue(third["path"].exists())

    def test_restore_guards_corrupt_missing_tables_and_force_flag(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir)
            mig = _run_manage(["migrate", "--noinput"], data_dir=data_dir)
            self.assertEqual(mig.returncode, 0, mig.stderr)
            db_path = data_dir / "db.sqlite3"

            # Corrupt file rejected.
            corrupt = data_dir / "corrupt.sqlite3"
            corrupt.write_bytes(b"not a sqlite database")
            with self.assertRaises(BackupError):
                restore_sqlite_backup(corrupt, target_path=db_path, force=True)

            # Valid SQLite DB missing Peculium tables rejected.
            empty_db = data_dir / "empty.sqlite3"
            conn = sqlite3.connect(str(empty_db))
            conn.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
            conn.commit()
            conn.close()
            with self.assertRaises(BackupError):
                restore_sqlite_backup(empty_db, target_path=db_path, force=True)

            # Valid backup refuses to overwrite without force=True.
            valid = create_sqlite_backup(
                output_path=data_dir / "valid.sqlite3",
                source_path=db_path,
            )
            with self.assertRaises(BackupError):
                restore_sqlite_backup(valid["path"], target_path=db_path, force=False)

            # Refuses restoring onto itself.
            with self.assertRaises(BackupError):
                restore_sqlite_backup(db_path, target_path=db_path, force=True)

    def test_cli_backup_and_fresh_restore_round_trip_with_invariant_audit(self):
        with tempfile.TemporaryDirectory() as src_dir, tempfile.TemporaryDirectory() as dst_dir:
            src_data = Path(src_dir)
            dst_data = Path(dst_dir)

            self.assertEqual(_run_manage(["migrate", "--noinput"], data_dir=src_data).returncode, 0)
            _seed_database(src_data)

            backup_file = src_data / "backups" / "roundtrip.sqlite3"
            backup_res = _run_manage(
                ["backup_db", "--output", str(backup_file)],
                data_dir=src_data,
            )
            self.assertEqual(backup_res.returncode, 0, backup_res.stderr)
            self.assertTrue(backup_file.exists())

            # Restore into a fresh empty data directory (simulating fresh Docker volume).
            restore_res = _run_manage(
                ["restore_db", str(backup_file)],
                data_dir=dst_data,
            )
            self.assertEqual(restore_res.returncode, 0, restore_res.stderr)
            self.assertIn("Post-restore ledger invariants OK.", restore_res.stdout)

            restored_db = dst_data / "db.sqlite3"
            self.assertTrue(restored_db.exists())
            self.assertEqual(stat.S_IMODE(restored_db.stat().st_mode), 0o600)

            verify_script = """
from decimal import Decimal
from ledger import selectors
from ledger.models import (
    ActualBankBalanceSnapshot,
    BankAccount,
    LedgerEntry,
    RecurringOccurrence,
    RecurringRule,
    TransactionTemplate,
)
assert BankAccount.objects.count() == 2
assert LedgerEntry.objects.count() == 4
assert ActualBankBalanceSnapshot.objects.count() == 1
assert TransactionTemplate.objects.count() == 1
assert RecurringRule.objects.count() == 1
assert RecurringOccurrence.objects.count() == 1
assert selectors.system_total(currency="EUR") == Decimal("945.56")
print("RESTORE_VERIFIED")
"""
            check_res = _run_manage(["shell", "-c", verify_script], data_dir=dst_data)
            self.assertEqual(check_res.returncode, 0, check_res.stderr)
            self.assertIn("RESTORE_VERIFIED", check_res.stdout)

            audit_res = _run_manage(["audit_invariants"], data_dir=dst_data)
            self.assertEqual(audit_res.returncode, 0, audit_res.stderr)

            # Overwriting an existing DB with --force creates a pre-restore safety backup.
            overwrite_res = _run_manage(
                ["restore_db", str(backup_file), "--force"],
                data_dir=dst_data,
            )
            self.assertEqual(overwrite_res.returncode, 0, overwrite_res.stderr)
            self.assertIn("Pre-restore safety backup:", overwrite_res.stdout)
            pre_backups = list((dst_data / "backups").glob("peculium-backup-*.sqlite3"))
            self.assertEqual(len(pre_backups), 1)
