from datetime import date as date_type

from django.core.management.base import BaseCommand, CommandError

from ledger import services


class Command(BaseCommand):
    help = "Post due automatic recurring transactions and transfers in UTC."

    def add_arguments(self, parser):
        parser.add_argument(
            "--as-of",
            dest="as_of",
            default=None,
            help="UTC date cutoff in YYYY-MM-DD format (defaults to current UTC date).",
        )
        parser.add_argument(
            "--quiet",
            action="store_true",
            help="Suppress summary output when no occurrences were posted.",
        )

    def handle(self, *args, **options):
        as_of_raw = options.get("as_of")
        as_of = None
        if as_of_raw is not None:
            try:
                as_of = date_type.fromisoformat(as_of_raw)
            except ValueError as exc:
                raise CommandError(
                    f"Invalid --as-of date '{as_of_raw}'. Expected YYYY-MM-DD."
                ) from exc

        result = services.run_due_automatic_rules(as_of=as_of)
        posted = result["posted_count"]
        as_of_str = result["as_of_date"].isoformat()

        if result["errors"]:
            for err in result["errors"]:
                self.stderr.write(f"Error processing rule {err['rule_id']} ({err['rule_name']}): {err['error']}")

        if posted > 0 or not options.get("quiet"):
            self.stdout.write(
                f"Posted {posted} automatic recurring occurrence(s) as of {as_of_str} UTC."
            )

        if result["errors"]:
            raise CommandError(
                f"{len(result['errors'])} recurring rule(s) failed while posting due occurrences."
            )
