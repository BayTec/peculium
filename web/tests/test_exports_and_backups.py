import io
import json
import sqlite3
import tempfile
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from ledger import services
from web.models import complete_initial_setup

User = get_user_model()


class ExportsAndBackupsWebTests(TestCase):
    def setUp(self):
        self.admin = complete_initial_setup(
            username="admin",
            password="StrongAdmin!2026",
        )
        self.member = User.objects.create_user("member", "", "StrongMember!2026")
        account = services.create_account(name="Main")
        bucket = services.create_bucket(bank_account=account, name="Everyday")
        services.record_external_entry(
            bucket=bucket,
            amount=Decimal("250.00"),
            label="Salary",
            date=date(2026, 12, 1),
            actor=self.admin,
        )

    def test_unauthenticated_requests_redirect_to_login(self):
        for url in (
            reverse("export_json"),
            reverse("export_csv"),
            reverse("backup_download"),
        ):
            response = self.client.get(url) if url != reverse("backup_download") else self.client.post(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn(reverse("login"), response["Location"])

    def test_household_member_can_export_but_cannot_download_sqlite_backup(self):
        self.client.force_login(self.member)

        settings_res = self.client.get(reverse("settings"))
        self.assertEqual(settings_res.status_code, 200)
        self.assertContains(settings_res, reverse("export_json"))
        self.assertNotContains(settings_res, reverse("backup_download"))

        json_res = self.client.get(reverse("export_json"))
        self.assertEqual(json_res.status_code, 200)
        self.assertEqual(json_res["Cache-Control"], "no-store")
        self.assertEqual(json_res["Content-Type"], "application/json; charset=utf-8")
        self.assertIn("attachment; filename=\"peculium-export-", json_res["Content-Disposition"])
        payload = json.loads(json_res.content.decode("utf-8"))
        self.assertEqual(payload["summary"]["system_total_eur"], "250.00")

        entries_res = self.client.get(reverse("export_csv"), {"dataset": "entries"})
        self.assertEqual(entries_res.status_code, 200)
        self.assertEqual(entries_res["Cache-Control"], "no-store")
        self.assertEqual(entries_res["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("250.00", entries_res.content.decode("utf-8"))

        snaps_res = self.client.get(reverse("export_csv"), {"dataset": "snapshots"})
        self.assertEqual(snaps_res.status_code, 200)
        self.assertEqual(snaps_res["Cache-Control"], "no-store")

        bundle_res = self.client.get(reverse("export_csv"), {"dataset": "bundle"})
        self.assertEqual(bundle_res.status_code, 200)
        self.assertEqual(bundle_res["Cache-Control"], "no-store")
        self.assertEqual(bundle_res["Content-Type"], "application/zip")
        with zipfile.ZipFile(io.BytesIO(bundle_res.content), "r") as zf:
            self.assertIn("entries.csv", zf.namelist())

        invalid_res = self.client.get(reverse("export_csv"), {"dataset": "nope"})
        self.assertEqual(invalid_res.status_code, 400)

        backup_res = self.client.post(reverse("backup_download"))
        self.assertEqual(backup_res.status_code, 403)

    def test_admin_can_download_sqlite_backup_and_temp_dir_is_cleaned(self):
        self.client.force_login(self.admin)

        settings_res = self.client.get(reverse("settings"))
        self.assertEqual(settings_res.status_code, 200)
        self.assertContains(settings_res, reverse("backup_download"))

        get_res = self.client.get(reverse("backup_download"))
        self.assertEqual(get_res.status_code, 405)

        captured_paths = []

        def fake_create_backup(*, output_path, verify=True):
            dest = Path(output_path)
            captured_paths.append(dest)
            conn = sqlite3.connect(str(dest))
            conn.execute("CREATE TABLE django_migrations (id INTEGER PRIMARY KEY)")
            conn.commit()
            conn.close()
            return {
                "path": dest,
                "size_bytes": dest.stat().st_size,
                "verified": verify,
                "pruned": [],
            }

        with patch("web.views.backups.create_sqlite_backup", side_effect=fake_create_backup):
            res = self.client.post(reverse("backup_download"))
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res["Content-Type"], "application/vnd.sqlite3")
            self.assertEqual(res["Cache-Control"], "no-store")
            self.assertIn(
                'attachment; filename="peculium-backup-',
                res["Content-Disposition"],
            )
            body = b"".join(res.streaming_content)

        self.assertTrue(body.startswith(b"SQLite format 3\x00"))
        self.assertEqual(len(captured_paths), 1)
        self.assertFalse(captured_paths[0].exists())
        self.assertFalse(captured_paths[0].parent.exists())
