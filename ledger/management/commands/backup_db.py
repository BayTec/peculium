from django.core.management.base import BaseCommand, CommandError

from ledger.backups import BackupError, create_sqlite_backup


class Command(BaseCommand):
    help = "Create a consistency-safe online SQLite backup of the Peculium database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            dest="output_path",
            default=None,
            help="Explicit destination path for the backup file.",
        )
        parser.add_argument(
            "--backup-dir",
            dest="backup_dir",
            default=None,
            help="Directory for timestamped backups (defaults to <PECULIUM_DATA_DIR>/backups).",
        )
        parser.add_argument(
            "--retain",
            type=int,
            default=None,
            help="Keep only the newest N timestamped peculium-backup-*.sqlite3 files in the backup directory.",
        )
        parser.add_argument(
            "--no-verify",
            action="store_true",
            help="Skip PRAGMA integrity_check and table verification on the created backup.",
        )

    def handle(self, *args, **options):
        try:
            result = create_sqlite_backup(
                output_path=options["output_path"],
                backup_dir=options["backup_dir"],
                retain=options["retain"],
                verify=not options["no_verify"],
            )
        except BackupError as exc:
            raise CommandError(str(exc)) from exc

        status = "verified" if result["verified"] else "unverified"
        pruned_count = len(result["pruned"])
        self.stdout.write(
            f"Backup created: {result['path']} ({result['size_bytes']} bytes, {status}, "
            f"pruned {pruned_count} old backup(s))."
        )
