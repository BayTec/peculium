from django.core.management.base import BaseCommand, CommandError

from ledger.invariants import find_invariant_violations


class Command(BaseCommand):
    help = "Audit ledger invariants without modifying financial data."

    def handle(self, *args, **options):
        violations = find_invariant_violations()
        if violations:
            for violation in violations:
                self.stderr.write(violation)
            raise CommandError("; ".join(violations))
        self.stdout.write("Ledger invariants OK")
