from datetime import timedelta

from django import urls
from django.test import override_settings
from django.utils import timezone
from django.utils.translation import override as translation_override

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.ops.models import Component, OpsStatus
from apps.ops.service import record_status

from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now


def _login(client, user):
    client.logout()
    client.post(urls.reverse("accounts:login"), {"username": user.username, "password": TEST_PASSWORD})
    if not user.mfa_enabled:
        enable_mfa(user)
        user.refresh_from_db()
    client.post(urls.reverse("accounts:login_totp"), {"code": totp_now(user)})


class HealthDashboardSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.sysadmin = make_user("sysroot", "sysadmin")
        self.head = make_user("chief", "head")
        self.auditor = make_user("auditor1", "auditor")


class HealthPermissionTests(HealthDashboardSetup):
    def test_sysadmin_can_view_health_page(self):
        _login(self.client, self.sysadmin)
        response = self.client.get("/ops/health/")
        self.assertEqual(response.status_code, 200)

    def test_head_is_denied(self):
        _login(self.client, self.head)
        response = self.client.get("/ops/health/")
        self.assertEqual(response.status_code, 403)

    def test_auditor_is_denied(self):
        _login(self.client, self.auditor)
        response = self.client.get("/ops/health/")
        self.assertEqual(response.status_code, 403)

    def test_anonymous_redirects_to_login(self):
        response = self.client.get("/ops/health/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response["Location"])


class HealthDataTests(HealthDashboardSetup):
    def test_missing_data_shows_all_components_unknown(self):
        _login(self.client, self.sysadmin)
        response = self.client.get("/ops/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["components"]), len(Component.choices))
        for row in response.context["components"]:
            self.assertEqual(row["status"], "unknown")
            self.assertFalse(row["stale"])
        self.assertNotContains(response, "سليم")

    def test_fresh_ok_status_shows_ok(self):
        record_status("backup", "ok", source="scripts/backup.sh", audit=False)
        _login(self.client, self.sysadmin)
        response = self.client.get("/ops/health/")
        rows = {row["component"]: row for row in response.context["components"]}
        self.assertEqual(rows["backup"]["status"], "ok")
        self.assertFalse(rows["backup"]["stale"])

    def test_failed_status_shows_failed_not_ok(self):
        record_status("backup", "failed", source="scripts/backup.sh", detail="disk full", audit=False)
        _login(self.client, self.sysadmin)
        response = self.client.get("/ops/health/")
        rows = {row["component"]: row for row in response.context["components"]}
        self.assertEqual(rows["backup"]["status"], "failed")
        self.assertNotContains(response, "سليم")

    @override_settings(USE_TZ=True)
    def test_stale_ok_becomes_unknown(self):
        record_status("backup", "ok", source="scripts/backup.sh", audit=False)
        row = OpsStatus.objects.get(component="backup")
        threshold = 93600
        OpsStatus.objects.filter(pk=row.pk).update(
            checked_at=timezone.now() - timedelta(seconds=threshold + 60)
        )
        _login(self.client, self.sysadmin)
        response = self.client.get("/ops/health/")
        rows = {row["component"]: row for row in response.context["components"]}
        self.assertEqual(rows["backup"]["status"], "unknown")
        self.assertTrue(rows["backup"]["stale"])

    @override_settings(USE_TZ=True)
    def test_stale_failed_becomes_unknown(self):
        record_status("ntp", "failed", source="scripts/ntp_check.sh", audit=False)
        row = OpsStatus.objects.get(component="ntp")
        OpsStatus.objects.filter(pk=row.pk).update(
            checked_at=timezone.now() - timedelta(seconds=3600 + 120)
        )
        _login(self.client, self.sysadmin)
        response = self.client.get("/ops/health/")
        rows = {row["component"]: row for row in response.context["components"]}
        self.assertEqual(rows["ntp"]["status"], "unknown")
        self.assertTrue(rows["ntp"]["stale"])


class HealthI18nAndNavTests(HealthDashboardSetup):
    def test_page_renders_in_arabic(self):
        _login(self.client, self.sysadmin)
        response = self.client.get("/ops/health/")
        self.assertEqual(response.status_code, 200)

    @translation_override("en")
    def test_page_renders_in_english(self):
        _login(self.client, self.sysadmin)
        response = self.client.get("/ops/health/")
        self.assertEqual(response.status_code, 200)

    def test_nav_link_visible_to_sysadmin(self):
        _login(self.client, self.sysadmin)
        response = self.client.get("/ops/health/")
        self.assertContains(response, "/ops/health/")

    def test_nav_link_hidden_from_other_roles(self):
        _login(self.client, self.head)
        response = self.client.get("/")
        self.assertNotContains(response, "/ops/health/")
