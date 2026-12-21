"""«نسيت كلمة المرور» لا يكشف وجود الحساب، ويقيّد عنوان IP لكل الأسماء، ويبني الرابط من عنوان النظام المضبوط
لا من ترويسة Host، ويُبطل الرموز السابقة عند إصدار رمز جديد (ن-01، PRD A19)."""
from django.core import mail
from django.test import override_settings
from django.urls import reverse

from apps.accounts.models import PasswordResetToken

from tests.base import BaseUserTestCase
from tests.base import make_user


@override_settings(NOTIFICATIONS_BASE_URL="https://audit.example.test", ALLOWED_HOSTS=["testserver", "evil.example"])
class ForgotPasswordHardeningTests(BaseUserTestCase):
    def _request(self, username, ip="10.9.9.9", **extra):
        return self.client.post(reverse("accounts:forgot_password"), {"username": username}, REMOTE_ADDR=ip, **extra)

    def test_throttled_existing_account_gets_same_response_as_unknown(self):
        make_user("fp_user")
        for _ in range(3):
            self._request("fp_user", ip="10.0.0.1")
        throttled = self._request("fp_user", ip="10.0.0.2")
        unknown = self._request("nobody_here", ip="10.0.0.3")
        self.assertNotContains(throttled, "تم تجاوز عدد الطلبات")
        self.assertContains(throttled, "إن كان الحساب موجوداً")
        self.assertEqual(throttled.status_code, unknown.status_code)
        self.assertEqual(len(mail.outbox), 3)

    def test_ip_limit_counts_unknown_usernames(self):
        make_user("fp_victim")
        for name in ("ghost1", "ghost2", "ghost3"):
            self._request(name, ip="10.5.5.5")
        self._request("fp_victim", ip="10.5.5.5")
        self.assertEqual(PasswordResetToken.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_link_uses_configured_base_url_not_host_header(self):
        make_user("fp_host")
        self._request("fp_host", HTTP_HOST="evil.example")
        body = mail.outbox[-1].body
        self.assertIn("https://audit.example.test/", body)
        self.assertNotIn("evil.example", body)

    def test_new_request_invalidates_previous_tokens(self):
        make_user("fp_rotate")
        self._request("fp_rotate", ip="10.1.1.1")
        self._request("fp_rotate", ip="10.1.1.2")
        self.assertEqual(PasswordResetToken.objects.filter(user__username="fp_rotate", used_at__isnull=True).count(), 1)


class ForgotPasswordLinkFallbackTests(BaseUserTestCase):
    """دون NOTIFICATIONS_BASE_URL يبقى الرابط صالحاً على عنوان التشغيل الفعلي، ولا يُقبل Host خارج القائمة (ن-01)."""

    def _request(self, username, **extra):
        return self.client.post(reverse("accounts:forgot_password"), {"username": username}, REMOTE_ADDR="10.7.7.7", **extra)

    @override_settings(NOTIFICATIONS_BASE_URL="", ALLOWED_HOSTS=["127.0.0.1", "localhost"])
    def test_link_keeps_running_scheme_and_port_without_base_url(self):
        make_user("fp_local")
        self._request("fp_local", HTTP_HOST="127.0.0.1:8000")
        self.assertIn("http://127.0.0.1:8000/", mail.outbox[-1].body)

    @override_settings(NOTIFICATIONS_BASE_URL="", ALLOWED_HOSTS=["127.0.0.1"])
    def test_host_outside_allowed_hosts_is_rejected(self):
        make_user("fp_evil")
        response = self._request("fp_evil", HTTP_HOST="evil.example")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(NOTIFICATIONS_BASE_URL="", ALLOWED_HOSTS=["*"])
    def test_wildcard_allowed_hosts_never_uses_request_host(self):
        make_user("fp_wild")
        self._request("fp_wild", HTTP_HOST="evil.example")
        self.assertNotIn("evil.example", mail.outbox[-1].body)
