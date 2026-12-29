from datetime import datetime, timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from ledger import services

User = get_user_model()


class DisplayTimezoneSettingsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="alice", password="strong-password-123")
        self.account = services.create_account(name="Checking")
        self.client.force_login(self.user)

    def test_settings_updates_display_only_not_stored_utc_instant(self):
        taken_at = datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc)
        snap = services.record_bank_balance_snapshot(
            account=self.account,
            actual_balance=Decimal("100.00"),
            taken_at=taken_at,
        )

        # Default UTC
        resp_utc = self.client.get(reverse("account_detail", args=[self.account.pk]))
        self.assertContains(resp_utc, "2026-07-01 10:00 UTC")

        # Invalid timezone rejected
        resp_bad = self.client.post(reverse("settings"), {"timezone": "Invalid/Zone"})
        self.assertEqual(resp_bad.status_code, 200)
        self.assertEqual(services.get_display_timezone(), "UTC")

        # Valid timezone Europe/Berlin (CEST = UTC+2 in July)
        resp_ok = self.client.post(
            reverse("settings"),
            {"timezone": "Europe/Berlin"},
            follow=True,
        )
        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(services.get_display_timezone(), "Europe/Berlin")

        resp_berlin = self.client.get(reverse("account_detail", args=[self.account.pk]))
        self.assertContains(resp_berlin, "2026-07-01 12:00 CEST")

        snap.refresh_from_db()
        self.assertEqual(snap.taken_at, taken_at)
