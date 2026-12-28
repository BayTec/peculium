from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from web.models import HouseholdSetup, SetupAlreadyCompleted, complete_initial_setup

User = get_user_model()


class SetupAndAuthTests(TestCase):
    def test_uninitialized_app_redirects_to_setup(self):
        response = self.client.get(reverse("dashboard"))
        self.assertRedirects(response, reverse("setup"))

        response = self.client.get(reverse("login"))
        self.assertRedirects(response, reverse("setup"))

    def test_first_run_setup_creates_admin_logs_in_and_closes(self):
        response = self.client.post(
            reverse("setup"),
            {
                "username": "admin",
                "email": "admin@example.com",
                "password1": "StrongPass!99",
                "password2": "StrongPass!99",
            },
        )
        self.assertRedirects(response, reverse("dashboard"))

        self.assertTrue(HouseholdSetup.objects.filter(pk=1).exists())
        admin = User.objects.get(username="admin")
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)

        # Authenticated user hitting /setup/ redirects to dashboard.
        self.assertRedirects(self.client.get(reverse("setup")), reverse("dashboard"))

        # Unauthenticated POST to /setup/ cannot create a second admin.
        self.client.post(reverse("logout"))
        response = self.client.post(
            reverse("setup"),
            {
                "username": "attacker",
                "password1": "StrongPass!99",
                "password2": "StrongPass!99",
            },
        )
        self.assertRedirects(response, reverse("login"))
        self.assertFalse(User.objects.filter(username="attacker").exists())

    def test_complete_initial_setup_rejects_second_call(self):
        complete_initial_setup(username="first", password="StrongPass!99")
        with self.assertRaises(SetupAlreadyCompleted):
            complete_initial_setup(username="second", password="StrongPass!99")
        self.assertEqual(User.objects.count(), 1)

    def test_login_required_and_post_only_logout(self):
        complete_initial_setup(username="admin", password="StrongPass!99")
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

        self.client.post(
            reverse("login"),
            {"username": "admin", "password": "StrongPass!99"},
        )
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)

        # GET logout is rejected (POST-only).
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        self.assertRedirects(self.client.post(reverse("logout")), reverse("login"))
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)

    def test_household_user_management_admin_only_and_shared_ledger_access(self):
        admin = complete_initial_setup(username="admin", password="StrongPass!99")
        self.client.force_login(admin)

        response = self.client.post(
            reverse("household_user_create"),
            {
                "username": "partner",
                "email": "partner@example.com",
                "is_admin": False,
                "password1": "StrongPass!99",
                "password2": "StrongPass!99",
            },
        )
        self.assertRedirects(response, reverse("household_users"))
        partner = User.objects.get(username="partner")
        self.assertFalse(partner.is_staff)
        self.assertFalse(partner.is_superuser)

        # Member cannot access user management, but shares full ledger access.
        self.client.force_login(partner)
        self.assertEqual(self.client.get(reverse("household_users")).status_code, 403)
        self.assertEqual(self.client.get(reverse("household_user_create")).status_code, 403)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("account_create")).status_code, 200)

    def test_last_active_admin_cannot_be_deactivated_or_demoted(self):
        admin = complete_initial_setup(username="admin", password="StrongPass!99")
        self.client.force_login(admin)

        self.client.post(reverse("household_user_toggle_active", args=[admin.pk]))
        admin.refresh_from_db()
        self.assertTrue(admin.is_active)

        self.client.post(reverse("household_user_toggle_admin", args=[admin.pk]))
        admin.refresh_from_db()
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)

        # Adding a second admin allows demoting the first.
        second = User.objects.create_user(
            username="admin2",
            password="StrongPass!99",
            is_staff=True,
            is_superuser=True,
        )
        self.client.post(reverse("household_user_toggle_admin", args=[second.pk]))
        second.refresh_from_db()
        self.assertFalse(second.is_staff)
        self.assertFalse(second.is_superuser)
