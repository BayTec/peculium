import stat
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from peculium.proxy import TrustedProxyMiddleware
from peculium.settings import _load_or_create_secret_key


class SecurityAndHealthTests(TestCase):
    def test_health_endpoint_ok_without_auth_and_exempt_from_ssl_redirect(self):
        with override_settings(SECURE_SSL_REDIRECT=True):
            response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_spoofed_forwarded_headers_stripped_for_untrusted_proxy(self):
        factory = RequestFactory()
        captured = {}

        def view(request):
            captured["host"] = request.META.get("HTTP_X_FORWARDED_HOST")
            captured["proto"] = request.META.get("HTTP_X_FORWARDED_PROTO")
            captured["for"] = request.META.get("HTTP_X_FORWARDED_FOR")
            captured["port"] = request.META.get("HTTP_X_FORWARDED_PORT")
            captured["is_secure"] = request.is_secure()
            return HttpResponse("ok")

        middleware = TrustedProxyMiddleware(view)

        with override_settings(
            TRUSTED_PROXY_IPS=["10.0.0.0/8"],
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
            USE_X_FORWARDED_HOST=True,
        ):
            untrusted = factory.get(
                "/",
                REMOTE_ADDR="203.0.113.5",
                HTTP_X_FORWARDED_HOST="evil.example",
                HTTP_X_FORWARDED_PROTO="https",
                HTTP_X_FORWARDED_FOR="1.2.3.4",
                HTTP_X_FORWARDED_PORT="8443",
            )
            middleware(untrusted)
            self.assertIsNone(captured["host"])
            self.assertIsNone(captured["proto"])
            self.assertIsNone(captured["for"])
            self.assertIsNone(captured["port"])
            self.assertFalse(captured["is_secure"])

            trusted = factory.get(
                "/",
                REMOTE_ADDR="10.0.0.5",
                HTTP_X_FORWARDED_HOST="budget.example.com",
                HTTP_X_FORWARDED_PROTO="https",
                HTTP_X_FORWARDED_FOR="198.51.100.1",
                HTTP_X_FORWARDED_PORT="443",
            )
            middleware(trusted)
            self.assertEqual(captured["host"], "budget.example.com")
            self.assertEqual(captured["proto"], "https")
            self.assertTrue(captured["is_secure"])

    def test_forwarded_headers_stripped_when_trusted_proxy_list_empty(self):
        factory = RequestFactory()
        captured = {}

        def view(request):
            captured["host"] = request.META.get("HTTP_X_FORWARDED_HOST")
            captured["proto"] = request.META.get("HTTP_X_FORWARDED_PROTO")
            captured["is_secure"] = request.is_secure()
            return HttpResponse("ok")

        middleware = TrustedProxyMiddleware(view)
        with override_settings(
            TRUSTED_PROXY_IPS=[],
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
            USE_X_FORWARDED_HOST=True,
        ):
            req = factory.get(
                "/",
                REMOTE_ADDR="127.0.0.1",
                HTTP_X_FORWARDED_HOST="spoofed.example",
                HTTP_X_FORWARDED_PROTO="https",
            )
            middleware(req)
            self.assertIsNone(captured["host"])
            self.assertIsNone(captured["proto"])
            self.assertFalse(captured["is_secure"])

    def test_trusted_proxy_cidr_and_ipv6_matching(self):
        factory = RequestFactory()
        captured = {}

        def view(request):
            captured["host"] = request.get_host()
            captured["is_secure"] = request.is_secure()
            return HttpResponse("ok")

        middleware = TrustedProxyMiddleware(view)
        with override_settings(
            ALLOWED_HOSTS=["budget.example.com", "testserver"],
            TRUSTED_PROXY_IPS=["172.16.0.0/12", "::1", "fd00::/8"],
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
            USE_X_FORWARDED_HOST=True,
        ):
            for trusted_ip in ("172.18.0.5", "::1", "fd00::10"):
                req = factory.get(
                    "/",
                    REMOTE_ADDR=trusted_ip,
                    HTTP_X_FORWARDED_HOST="budget.example.com",
                    HTTP_X_FORWARDED_PROTO="https",
                )
                middleware(req)
                self.assertEqual(captured["host"], "budget.example.com")
                self.assertTrue(captured["is_secure"])

            untrusted_req = factory.get(
                "/",
                REMOTE_ADDR="192.0.2.99",
                HTTP_X_FORWARDED_HOST="budget.example.com",
                HTTP_X_FORWARDED_PROTO="https",
            )
            middleware(untrusted_req)
            self.assertEqual(captured["host"], "testserver")
            self.assertFalse(captured["is_secure"])

    def test_client_spoofed_proxy_headers_cannot_bypass_ssl_redirect_or_host_check(self):
        with override_settings(
            ALLOWED_HOSTS=["testserver", "budget.example.com"],
            TRUSTED_PROXY_IPS=["10.0.0.0/8"],
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
            USE_X_FORWARDED_HOST=True,
            SECURE_SSL_REDIRECT=True,
        ):
            # Untrusted client spoofing https still gets redirected to https.
            spoofed = self.client.get(
                reverse("login"),
                REMOTE_ADDR="203.0.113.42",
                HTTP_X_FORWARDED_PROTO="https",
                HTTP_X_FORWARDED_HOST="evil.example",
            )
            self.assertEqual(spoofed.status_code, 301)
            self.assertTrue(spoofed["Location"].startswith("https://testserver/"))

            # Trusted proxy forwarding https + allowed host is served directly.
            trusted = self.client.get(
                reverse("pwa_manifest"),
                REMOTE_ADDR="10.0.0.7",
                HTTP_X_FORWARDED_PROTO="https",
                HTTP_X_FORWARDED_HOST="budget.example.com",
            )
            self.assertEqual(trusted.status_code, 200)

    def test_secret_key_created_with_0600_and_reused(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            key_path = Path(tmpdir) / ".secret_key"
            first = _load_or_create_secret_key(key_path)
            self.assertTrue(first)
            mode = stat.S_IMODE(key_path.stat().st_mode)
            self.assertEqual(mode, 0o600)
            second = _load_or_create_secret_key(key_path)
            self.assertEqual(first, second)

    def test_handwritten_stylesheet_present_without_tailwind(self):
        css_path = finders.find("css/peculium.css")
        self.assertIsNotNone(css_path)
        content = Path(css_path).read_text(encoding="utf-8")
        self.assertIn(":root", content)
        self.assertIn("prefers-color-scheme: dark", content)
        self.assertNotIn('@import "tailwindcss"', content)
        self.assertFalse((settings.BASE_DIR / "web" / "static_src").exists())
