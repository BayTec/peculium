from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from ledger import services
from ledger.models import BankAccount, Bucket
from web.models import complete_initial_setup


class AccountAndBucketViewTests(TestCase):
    def setUp(self):
        self.user = complete_initial_setup(username="admin", password="StrongPass!99")
        self.client.force_login(self.user)

    def test_account_and_bucket_lifecycle_create_rename_archive_delete(self):
        response = self.client.post(reverse("account_create"), {"name": "Checking"})
        account = BankAccount.objects.get(name="Checking")
        self.assertRedirects(response, reverse("account_detail", args=[account.pk]))

        self.client.post(reverse("account_rename", args=[account.pk]), {"name": "Main Checking"})
        account.refresh_from_db()
        self.assertEqual(account.name, "Main Checking")

        self.client.post(
            reverse("account_bucket_create", args=[account.pk]),
            {"name": "Groceries"},
        )
        bucket = Bucket.objects.get(name="Groceries")

        self.client.post(reverse("bucket_rename", args=[bucket.pk]), {"name": "Food"})
        bucket.refresh_from_db()
        self.assertEqual(bucket.name, "Food")

        self.client.post(reverse("bucket_archive", args=[bucket.pk]))
        bucket.refresh_from_db()
        self.assertTrue(bucket.archived)

        self.client.post(reverse("bucket_unarchive", args=[bucket.pk]))
        bucket.refresh_from_db()
        self.assertFalse(bucket.archived)

        # Empty bucket and account can be deleted.
        self.client.post(reverse("bucket_delete", args=[bucket.pk]))
        self.assertFalse(Bucket.objects.filter(pk=bucket.pk).exists())

        self.client.post(reverse("account_archive", args=[account.pk]))
        account.refresh_from_db()
        self.assertTrue(account.archived)

        response = self.client.get(reverse("dashboard"))
        self.assertNotContains(response, reverse("account_detail", args=[account.pk]))
        response = self.client.get(f"{reverse('dashboard')}?archived=1")
        self.assertContains(response, reverse("account_detail", args=[account.pk]))
        self.assertContains(response, "Main Checking")

        self.client.post(reverse("account_unarchive", args=[account.pk]))
        account.refresh_from_db()
        self.assertFalse(account.archived)

        self.client.post(reverse("account_delete", args=[account.pk]))
        self.assertFalse(BankAccount.objects.filter(pk=account.pk).exists())

    def test_non_empty_account_and_bucket_refuse_delete_and_archived_balance_counts(self):
        account = services.create_account(name="Checking")
        bucket = services.create_bucket(bank_account=account, name="Food")
        services.record_external_entry(
            bucket=bucket,
            amount=Decimal("-25.50"),
            label="Market",
            actor=self.user,
        )

        # Refuse deleting bucket or account with history.
        self.client.post(reverse("bucket_delete", args=[bucket.pk]))
        self.assertTrue(Bucket.objects.filter(pk=bucket.pk).exists())
        self.client.post(reverse("account_delete", args=[account.pk]))
        self.assertTrue(BankAccount.objects.filter(pk=account.pk).exists())

        # Archiving bucket still counts in account calculated balance and shows negative warning.
        services.archive_bucket(bucket)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "-25,50€")
        self.assertContains(response, "Negative balance warning")
        self.assertContains(response, "Overdraft")

        detail = self.client.get(reverse("account_detail", args=[account.pk]))
        self.assertContains(detail, "-25,50€")
        self.assertContains(detail, "Overdraft")
        self.assertContains(detail, "Archived")

    def test_zero_balance_bucket_does_not_render_negative_warning(self):
        account = services.create_account(name="Trade Republic")
        salary = services.create_bucket(bank_account=account, name="Salary")
        housing = services.create_bucket(bank_account=account, name="Housing")

        services.record_external_entry(
            bucket=salary,
            amount=Decimal("1153.57"),
            label="Paycheck",
            actor=self.user,
        )
        services.transfer_between_buckets(
            source=salary,
            destination=housing,
            amount=Decimal("1153.57"),
            note="initial adjustment",
            actor=self.user,
        )
        services.transfer_between_buckets(
            source=housing,
            destination=salary,
            amount=Decimal("1100.00"),
            note="rebalance",
            actor=self.user,
        )
        services.record_external_entry(
            bucket=housing,
            amount=Decimal("-53.57"),
            label="Utilities",
            actor=self.user,
        )
        services.record_external_entry(
            bucket=salary,
            amount=Decimal("-1100.00"),
            label="Rent",
            actor=self.user,
        )

        for url in (
            reverse("bucket_detail", args=[housing.pk]),
            reverse("account_detail", args=[account.pk]),
            reverse("dashboard"),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "0,00€")
            self.assertNotContains(response, "Negative balance")
            self.assertNotContains(response, "Overspending: bucket balance is negative.")
            self.assertNotContains(response, "Overdraft")
            self.assertNotContains(response, "stat-value tabular-nums amount-negative")

        services.archive_bucket(housing)
        services.archive_account(account)
        archive_resp = self.client.get(reverse("archive"))
        self.assertEqual(archive_resp.status_code, 200)
        self.assertContains(archive_resp, "0,00€")
        self.assertNotContains(archive_resp, "Negative balance")
        self.assertNotContains(archive_resp, "Overspending: bucket balance is negative.")
        self.assertNotContains(archive_resp, "Overdraft")
