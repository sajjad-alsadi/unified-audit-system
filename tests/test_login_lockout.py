from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import make_user
from tests.base import totp_now


class LoginLockoutTests(BaseUserTestCase):
    def _post_login(self, username, password):
        return self.client.post(reverse("accounts:login"), {"username": username, "password": password})

    def test_lockout_after_3_failures(self):
        make_user("locked_user")
        for _ in range(3):
            response = self._post_login("locked_user", "Wrong!Password1")
        user = User.objects.get(username="locked_user")
        self.assertIsNotNone(user.locked_until)
        self.assertGreater(user.locked_until, timezone.now() + timedelta(minutes=29))
        self.assertInAuditLog("account_locked", username="locked_user", result="failed")

    def test_correct_password_still_blocked_while_locked(self):
        user = make_user("locked_user")
        user.locked_until = timezone.now() + timedelta(minutes=30)
        user.save(update_fields=["locked_until"])
        response = self._post_login("locked_user", TEST_PASSWORD)
        self.assertContains(response, "غير صحيح")

    def test_successful_login_records_event_and_requires_totp(self):
        user = make_user("mfa_user")
        enable_mfa = None
        from tests.base import enable_mfa as enable

        enable(user)
        self._post_login("mfa_user", TEST_PASSWORD)
        response = self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        self.assertRedirects(response, reverse("core:dashboard"), fetch_redirect_response=False)
        self.assertInAuditLog("login_success", username="mfa_user")

    def test_generic_error_message(self):
        make_user("locked_user")
        response = self._post_login("locked_user", "Wrong!Password1")
        self.assertContains(response, "غير صحيح")
        self.assertNotContains(response, "مقفل")

    def test_soft_deleted_active_account_gets_generic_error(self):
        make_user("deleted_active", is_deleted=True)
        response = self._post_login("deleted_active", TEST_PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "اسم المستخدم أو كلمة المرور غير صحيح")
        self.assertNotIn("pending_user_id", self.client.session)


class LoginIpThrottleTests(BaseUserTestCase):
    def _post_login_from(self, ip, username, password):
        return self.client.post(
            reverse("accounts:login"),
            {"username": username, "password": password},
            REMOTE_ADDR=ip,
        )

    def test_ip_throttle_blocks_password_spraying_after_threshold(self):
        from django.test import override_settings

        make_user("spray_target")
        with override_settings(LOGIN_IP_MAX_FAILURES=3, LOGIN_IP_WINDOW_MINUTES=15):
            for i in range(3):
                self._post_login_from("10.50.0.9", f"sprayed_{i}", "Wrong!Password1")
            response = self._post_login_from("10.50.0.9", "spray_target", TEST_PASSWORD)
        user = User.objects.get(username="spray_target")
        self.assertIsNone(user.locked_until)
        self.assertNotIn("pending_user_id", self.client.session)
        self.assertInAuditLog("login_throttled", username="spray_target", result="failed")

    def test_ip_throttle_below_threshold_allows_login(self):
        from django.test import override_settings

        make_user("normal_user")
        with override_settings(LOGIN_IP_MAX_FAILURES=3, LOGIN_IP_WINDOW_MINUTES=15):
            self._post_login_from("10.50.1.9", "ghost_1", "Wrong!Password1")
            self._post_login_from("10.50.1.9", "ghost_2", "Wrong!Password1")
            response = self._post_login_from("10.50.1.9", "normal_user", TEST_PASSWORD)
        self.assertEqual(response.status_code, 302)

    def test_ip_throttle_counts_only_that_ip(self):
        from django.test import override_settings

        make_user("other_ip_user")
        with override_settings(LOGIN_IP_MAX_FAILURES=3, LOGIN_IP_WINDOW_MINUTES=15):
            for i in range(5):
                self._post_login_from("10.50.2.9", f"ghost_{i}", "Wrong!Password1")
            response = self._post_login_from("10.50.2.10", "other_ip_user", TEST_PASSWORD)
        self.assertEqual(response.status_code, 302)

    def test_successful_logins_do_not_trigger_ip_throttle(self):
        from django.test import override_settings

        from apps.auditlog.models import AuditEvent

        make_user("clean_ip_user")
        with override_settings(LOGIN_IP_MAX_FAILURES=3, LOGIN_IP_WINDOW_MINUTES=15):
            for _ in range(5):
                response = self._post_login_from("10.50.3.9", "clean_ip_user", TEST_PASSWORD)
                self.assertEqual(response.status_code, 302)
                self.client.logout()
        failures = AuditEvent.objects.filter(event_code="login_failed", ip_address="10.50.3.9").count()
        self.assertEqual(failures, 0)
