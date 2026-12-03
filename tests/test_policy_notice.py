from django.test import override_settings
from django.urls import reverse

from django.conf import settings

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _full_login(client, username):
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    from apps.accounts.models import User

    user = User.objects.get(username=username)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class PolicyNoticeTests(BaseUserTestCase):
    def test_notice_shown_on_first_login_until_ack(self):
        user = make_user("notice_user")
        enable_mfa(user)
        _full_login(self.client, "notice_user")
        response = self.client.get(reverse("core:dashboard"))
        self.assertContains(response, "سياسة الاستخدام الآمن")
        self.client.post(reverse("accounts:policy_ack"))
        response = self.client.get(reverse("core:dashboard"))
        self.assertNotContains(response, "أقر بالاطلاع")
        user.refresh_from_db()
        self.assertEqual(user.policy_notice_version, settings.POLICY_NOTICE_VERSION)
        self.assertInAuditLog("policy_notice_acknowledged", username="notice_user")

    def test_notice_reappears_when_version_bumps(self):
        user = make_user("notice_user")
        enable_mfa(user)
        _full_login(self.client, "notice_user")
        self.client.post(reverse("accounts:policy_ack"))
        self.assertNotContains(self.client.get(reverse("core:dashboard")), "سياسة الاستخدام الآمن")

        with override_settings(POLICY_NOTICE_VERSION="2.0"):
            self.assertContains(self.client.get(reverse("core:dashboard")), "سياسة الاستخدام الآمن")
            self.client.post(reverse("accounts:policy_ack"))
            self.assertNotContains(self.client.get(reverse("core:dashboard")), "سياسة الاستخدام الآمن")
            user.refresh_from_db()
            self.assertEqual(user.policy_notice_version, "2.0")

    def test_ack_requires_authentication(self):
        response = self.client.post(reverse("accounts:policy_ack"))
        self.assertEqual(response.status_code, 302)
        from apps.auditlog.models import AuditEvent

        self.assertFalse(AuditEvent.objects.filter(event_code="policy_notice_acknowledged").exists())
