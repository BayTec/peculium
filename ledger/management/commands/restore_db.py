from django.core.management.base import BaseCommand, CommandError

from ledger.backups import BackupError, restore_sqlite_backup
from ledger.invariants import find_invariant_violations


class Command(BaseCommand):
    help = "Restore the Peculium SQLite database from a verified backup file."

    def add_arguments(self, parser):
        parser.add_argument(
            "backup_path",
            help="Path to the SQLite backup file to restore.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Overwrite the target database if it already exists.",
        )
        parser.add_argument(
            "--no-pre-backup",
            action="store_true",
            help="Skip creating a safety backup of the existing database before restoring.",
        )
        parser.add_argument(
            "--skip-audit",
            action="store_true",
            help="Skip running ledger invariant verification after restore.",
        )

    def handle(self, *args, **options):
        try:
            result = restore_sqlite_backup(
                options["backup_path"],
                force=options["force"],
                pre_backup=not options["no_pre_backup"],
            )
        except BackupError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            f"Restored {result['source']} -> {result['restored_to']}."
        )
        if result["pre_backup_path"] is not None:
            self.stdout.write(f"Pre-restore safety backup: {result['pre_backup_path']}")

        if not options["skip_audit"]:
            violations = find_invariant_violations()
            if violations:
                for violation in violations:
                    self.stderr.write(violation)
                raise CommandError(
                    f"Restored database failed invariant audit ({len(violations)} violation(s))."
                )
            self.stdout.write("Post-restore ledger invariants OK.")
