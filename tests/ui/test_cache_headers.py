"""J12 (J-C): الصفحات المصادَقة يجب ألا تُخزَّن (Cache-Control: no-store) — دفاع بالعمق لنظام «محدود التداول».

يعمل في الحزمة العادية بلا متصفح. الاختبار مُعلَّم expectedFailure حتى تُصلحه شريحة P0-د
(وسيط واحد على كل صفحة مصادَقة)، فحين يُصلَح يفشل «نجاحاً غير متوقع» ويُزال التعليم.
"""
import unittest

from django.test import Client, TestCase, override_settings

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import UserSession
from tests.base import enable_mfa, make_user

PAGES = ["/", "/engagements/", "/findings/followup/", "/universe/", "/profile/", "/audit-log/", "/reports/", "/notifications/"]


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AuthenticatedPagesCacheTests(TestCase):
    def setUp(self):
        SeedRoles().handle()
        self.user = make_user("cache1", "head")
        enable_mfa(self.user)
        self.client = Client()
        self.client.force_login(self.user)
        UserSession.objects.create(session_key=self.client.session.session_key, user=self.user, ip_address="127.0.0.1")

    def test_pages_are_reachable_for_the_probe_user(self):
        for path in PAGES:
            self.assertEqual(self.client.get(path).status_code, 200, path)

    @unittest.expectedFailure  # J-C: لا no-store على الصفحات المصادَقة؛ تُصلَح في P0-د (security-and-hardening)
    def test_authenticated_pages_send_no_store(self):
        missing = [p for p in PAGES if "no-store" not in self.client.get(p).headers.get("Cache-Control", "")]
        self.assertEqual(missing, [], "صفحات مصادَقة بلا Cache-Control: no-store")
