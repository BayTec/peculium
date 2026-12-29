import json
import re
import struct
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from ledger import selectors, services
from ledger.models import TransactionTemplate
from web.models import complete_initial_setup

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _read_png_dimensions(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if not data.startswith(PNG_SIGNATURE):
        raise AssertionError(f"{path} does not start with a valid PNG signature")
    length, chunk_type = struct.unpack(">I4s", data[8:16])
    if chunk_type != b"IHDR" or length != 13:
        raise AssertionError(f"{path} does not contain a valid IHDR chunk")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


class PwaAssetAndManifestTests(TestCase):
    def test_manifest_served_publicly_with_same_origin_scope_and_valid_icons(self):
        response = self.client.get(reverse("pwa_manifest"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"], "application/manifest+json; charset=utf-8"
        )
        self.assertEqual(response["Cache-Control"], "no-cache")

        manifest = json.loads(response.content.decode("utf-8"))
        self.assertEqual(manifest["id"], "/")
        self.assertEqual(manifest["start_url"], "/")
        self.assertEqual(manifest["scope"], "/")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["name"], "Peculium")

        expected_icons = {
            ("192x192", "any"): (192, 192),
            ("512x512", "any"): (512, 512),
            ("512x512", "maskable"): (512, 512),
        }
        seen = {}
        for icon in manifest["icons"]:
            self.assertTrue(icon["src"].startswith("/static/icons/"))
            self.assertEqual(icon["type"], "image/png")
            rel = icon["src"].removeprefix("/static/")
            found = finders.find(rel)
            self.assertIsNotNone(found, f"Icon asset missing: {rel}")
            dims = _read_png_dimensions(Path(found))
            seen[(icon["sizes"], icon["purpose"])] = dims
        self.assertEqual(seen, expected_icons)

        apple_icon = finders.find("icons/apple-touch-icon.png")
        self.assertIsNotNone(apple_icon)
        self.assertEqual(_read_png_dimensions(Path(apple_icon)), (180, 180))

        svg_icon = finders.find("icons/icon.svg")
        self.assertIsNotNone(svg_icon)
        self.assertIn("<svg", Path(svg_icon).read_text(encoding="utf-8"))

        shortcut_urls = [item["url"] for item in manifest["shortcuts"]]
        self.assertEqual(
            shortcut_urls,
            ["/quick/", "/quick/?tab=transfer", "/quick/?tab=templates"],
        )

    def test_service_worker_caches_static_only_and_never_financial_html(self):
        response = self.client.get(reverse("service_worker"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"], "application/javascript; charset=utf-8"
        )
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        self.assertEqual(response["Cache-Control"], "no-cache")

        body = response.content.decode("utf-8")
        cache_match = re.search(r'const CACHE_NAME = ("[^"]+");', body)
        precache_match = re.search(r"const PRECACHE_URLS = (\[[^\]]+\]);", body)
        offline_match = re.search(r'const OFFLINE_URL = ("[^"]+");', body)
        self.assertIsNotNone(cache_match)
        self.assertIsNotNone(precache_match)
        self.assertIsNotNone(offline_match)

        cache_name = json.loads(cache_match.group(1))
        precache_urls = json.loads(precache_match.group(1))
        offline_url = json.loads(offline_match.group(1))

        self.assertTrue(cache_name.startswith("peculium-static-v"))
        self.assertTrue(offline_url.startswith("/static/pwa/offline.html"))
        self.assertIn(offline_url, precache_urls)

        for url in precache_urls:
            self.assertTrue(
                url.startswith("/static/"),
                f"Non-static URL must never be precached: {url}",
            )
            rel = url.removeprefix("/static/")
            self.assertIsNotNone(finders.find(rel), f"Precached asset missing: {rel}")

        # Must never precache financial HTML endpoints
        for forbidden in ('"/"', '"/quick/"', '"/insights/"', '"/transactions/"', '"/settings/"'):
            self.assertNotIn(forbidden, precache_match.group(1))

        # Must ignore non-GET and avoid caching navigation HTML responses
        self.assertIn('request.method !== "GET"', body)
        self.assertIn("url.origin !== self.location.origin", body)
        self.assertIn('request.mode === "navigate"', body)
        self.assertIn('url.pathname.startsWith("/static/")', body)

        offline_path = finders.find("pwa/offline.html")
        self.assertIsNotNone(offline_path)
        offline_html = Path(offline_path).read_text(encoding="utf-8")
        self.assertIn("does not cache authenticated financial data", offline_html)

    def test_manifest_and_sw_work_with_compressed_manifest_static_storage(self):
        with tempfile.TemporaryDirectory() as tmp_static:
            with override_settings(
                STATIC_ROOT=Path(tmp_static),
                DEBUG=False,
                STORAGES={
                    "default": {
                        "BACKEND": "django.core.files.storage.FileSystemStorage",
                    },
                    "staticfiles": {
                        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
                    },
                },
            ):
                call_command("collectstatic", interactive=False, verbosity=0)

                manifest_resp = self.client.get(reverse("pwa_manifest"))
                self.assertEqual(manifest_resp.status_code, 200)
                manifest = json.loads(manifest_resp.content.decode("utf-8"))
                self.assertRegex(
                    manifest["icons"][0]["src"],
                    r"^/static/icons/icon-192\.[0-9a-f]+\.png$",
                )

                sw_resp = self.client.get(reverse("service_worker"))
                self.assertEqual(sw_resp.status_code, 200)
                sw_body = sw_resp.content.decode("utf-8")
                self.assertRegex(
                    sw_body,
                    r"/static/css/peculium\.[0-9a-f]+\.css",
                )
                self.assertRegex(
                    sw_body,
                    r"/static/js/pwa\.[0-9a-f]+\.js",
                )

    def test_manifest_and_sw_behind_trusted_https_proxy(self):
        with override_settings(
            TRUSTED_PROXY_IPS=["10.0.0.0/8"],
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
            USE_X_FORWARDED_HOST=True,
            ALLOWED_HOSTS=["localhost", "127.0.0.1", "testserver", "budget.example.com"],
        ):
            manifest_resp = self.client.get(
                reverse("pwa_manifest"),
                REMOTE_ADDR="10.0.0.2",
                HTTP_X_FORWARDED_HOST="budget.example.com",
                HTTP_X_FORWARDED_PROTO="https",
            )
            self.assertEqual(manifest_resp.status_code, 200)

            sw_resp = self.client.get(
                reverse("service_worker"),
                REMOTE_ADDR="10.0.0.2",
                HTTP_X_FORWARDED_HOST="budget.example.com",
                HTTP_X_FORWARDED_PROTO="https",
            )
            self.assertEqual(sw_resp.status_code, 200)
            self.assertEqual(sw_resp["Service-Worker-Allowed"], "/")


class PwaLayoutAndQuickEntryTests(TestCase):
    def setUp(self):
        self.user = complete_initial_setup(
            username="admin",
            email="admin@example.com",
            password="StrongHouseholdPassword!99",
        )
        self.account = services.create_account(name="Checking")
        self.savings = services.create_account(name="Savings")
        self.groceries = services.create_bucket(bank_account=self.account, name="Groceries")
        self.reserve = services.create_bucket(bank_account=self.savings, name="Reserve")
        self.tpl = services.create_template(
            name="Weekly shop",
            kind=TransactionTemplate.KIND_EXTERNAL,
            direction=TransactionTemplate.DIRECTION_EXPENSE,
            amount=Decimal("-45.00"),
            bucket=self.groceries,
            label="Supermarket",
            actor=self.user,
        )

    def test_pwa_head_tags_and_bottom_nav_visibility(self):
        # Logged-out login page has PWA metadata but NO mobile bottom nav.
        login_resp = self.client.get(reverse("login"))
        self.assertEqual(login_resp.status_code, 200)
        self.assertContains(login_resp, 'rel="manifest" href="/manifest.webmanifest"')
        self.assertContains(login_resp, "viewport-fit=cover")
        self.assertContains(login_resp, 'name="theme-color"')
        self.assertContains(login_resp, "apple-touch-icon")
        self.assertContains(login_resp, "pwa.js")
        self.assertContains(login_resp, "data-offline-banner")
        self.assertNotContains(login_resp, 'class="bottom-nav"')

        self.client.force_login(self.user)
        dash_resp = self.client.get(reverse("dashboard"))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, 'class="bottom-nav"')
        self.assertContains(dash_resp, 'class="has-bottom-nav"')
        self.assertContains(dash_resp, 'aria-current="page"')
        self.assertContains(dash_resp, 'href="/quick/"')

        settings_resp = self.client.get(reverse("settings"))
        self.assertContains(settings_resp, "data-pwa-status")
        self.assertContains(settings_resp, "data-pwa-install")

    def test_quick_entry_requires_auth(self):
        resp = self.client.get(reverse("quick_entry"))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/login/?next=%2Fquick%2F")

    def test_quick_entry_books_external_expense_and_income_and_add_another(self):
        self.client.force_login(self.user)
        services.record_external_entry(
            bucket=self.groceries,
            amount=Decimal("-10.00"),
            label="Bakery",
            date=date(2026, 12, 1),
            actor=self.user,
        )

        get_resp = self.client.get(reverse("quick_entry"))
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, 'id="recent-labels"')
        self.assertContains(get_resp, 'value="Bakery"')
        self.assertContains(get_resp, "Weekly shop")

        # Book expense with "Save & add another"
        resp = self.client.post(
            reverse("quick_entry"),
            {
                "quick_kind": "external",
                "after": "another",
                "tx-direction": "expense",
                "tx-amount": "12,34",
                "tx-label": "Coffee",
                "tx-bucket": self.groceries.pk,
                "tx-date": "2026-12-29",
                "tx-note": "Morning",
            },
        )
        self.assertRedirects(
            resp,
            f"/quick/?tab=expense&bucket={self.groceries.pk}&direction=expense",
        )
        self.assertEqual(selectors.bucket_balance(self.groceries), Decimal("-22.34"))

        # Book income with "done"
        resp2 = self.client.post(
            reverse("quick_entry"),
            {
                "quick_kind": "external",
                "after": "done",
                "tx-direction": "income",
                "tx-amount": "100.00",
                "tx-label": "Refund",
                "tx-bucket": self.groceries.pk,
                "tx-date": "2026-12-29",
                "tx-note": "",
            },
        )
        self.assertRedirects(resp2, reverse("account_detail", kwargs={"pk": self.account.pk}))
        self.assertEqual(selectors.bucket_balance(self.groceries), Decimal("77.66"))

    def test_quick_entry_transfer_and_validation_errors(self):
        self.client.force_login(self.user)
        # Same-bucket transfer rejected
        bad = self.client.post(
            reverse("quick_entry"),
            {
                "quick_kind": "transfer",
                "after": "done",
                "tr-amount": "15,00",
                "tr-source": self.groceries.pk,
                "tr-destination": self.groceries.pk,
                "tr-date": "2026-12-29",
                "tr-note": "",
            },
        )
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, "Source and destination buckets must differ.")
        self.assertEqual(selectors.system_total(), Decimal("0.00"))

        # Too many decimals rejected
        bad_amount = self.client.post(
            reverse("quick_entry"),
            {
                "quick_kind": "external",
                "after": "done",
                "tx-direction": "expense",
                "tx-amount": "1.234",
                "tx-label": "Bad",
                "tx-bucket": self.groceries.pk,
                "tx-date": "2026-12-29",
            },
        )
        self.assertEqual(bad_amount.status_code, 200)
        self.assertContains(bad_amount, "at most two decimal places")

        # Valid transfer with "Save & add another"
        ok = self.client.post(
            reverse("quick_entry"),
            {
                "quick_kind": "transfer",
                "after": "another",
                "tr-amount": "25,50",
                "tr-source": self.groceries.pk,
                "tr-destination": self.reserve.pk,
                "tr-date": "2026-12-29",
                "tr-note": "Save",
            },
        )
        self.assertRedirects(
            ok,
            f"/quick/?tab=transfer&source={self.groceries.pk}&destination={self.reserve.pk}",
        )
        self.assertEqual(selectors.bucket_balance(self.groceries), Decimal("-25.50"))
        self.assertEqual(selectors.bucket_balance(self.reserve), Decimal("25.50"))
        self.assertEqual(selectors.system_total(), Decimal("0.00"))

    def test_quick_entry_ignores_external_next_redirect_and_template_run_returns_to_quick(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse("quick_entry"),
            {
                "quick_kind": "external",
                "after": "done",
                "next": "https://evil.example/phish",
                "tx-direction": "expense",
                "tx-amount": "5,00",
                "tx-label": "Snack",
                "tx-bucket": self.groceries.pk,
                "tx-date": "2026-12-29",
            },
        )
        self.assertRedirects(resp, reverse("account_detail", kwargs={"pk": self.account.pk}))

        tpl_resp = self.client.post(
            reverse("template_run", kwargs={"pk": self.tpl.pk}),
            {
                "next": "/quick/?tab=templates",
                "direction": "expense",
                "bucket": self.groceries.pk,
                "amount": "45,00",
                "label": "Supermarket",
                "date": "2026-12-29",
                "note": "",
            },
        )
        self.assertRedirects(tpl_resp, "/quick/?tab=templates")
        self.assertEqual(selectors.bucket_balance(self.groceries), Decimal("-50.00"))

    def test_quick_entry_works_behind_trusted_https_proxy(self):
        self.client.force_login(self.user)
        with override_settings(
            TRUSTED_PROXY_IPS=["10.0.0.0/8"],
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
            USE_X_FORWARDED_HOST=True,
            ALLOWED_HOSTS=["localhost", "127.0.0.1", "testserver", "budget.example.com"],
        ):
            resp = self.client.get(
                reverse("quick_entry"),
                REMOTE_ADDR="10.0.0.2",
                HTTP_X_FORWARDED_HOST="budget.example.com",
                HTTP_X_FORWARDED_PROTO="https",
            )
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "Quick entry")
