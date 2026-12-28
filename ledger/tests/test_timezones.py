from datetime import timedelta, timezone
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from ledger import services


class TimezoneTests(TestCase):
    def test_display_timezone_only_converts_presentation_instant(self):
        account = services.create_account(name="Everyday")
        bucket = services.create_bucket(bank_account=account, name="Main")
        entry = services.record_external_entry(
            bucket=bucket,
            amount=Decimal("10.00"),
            label="Salary",
        )
        stored = entry.created_at
        self.assertEqual(stored.utcoffset(), timedelta(0))

        services.set_display_timezone("Europe/Berlin")
        displayed = services.to_display_timezone(stored)

        self.assertEqual(displayed.astimezone(timezone.utc), stored)
        self.assertNotEqual(displayed.utcoffset(), timedelta(0))
        entry.refresh_from_db()
        self.assertEqual(entry.created_at, stored)
        self.assertEqual(entry.amount, Decimal("10.00"))

        with self.assertRaises(ValidationError):
            services.set_display_timezone("Not/A_Real_Zone")
