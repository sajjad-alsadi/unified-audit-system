from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class RecoveryLockoutTests(BaseUserTestCase):
    def _start_pending(self, username="recovery_user"):
        user = make_user(username)
        self.codes = enable_mfa(user)
        response = self.client.post(
            reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD}
        )
        self.assertEqual(response.status_code, 302)
        return user

    def _post_recovery(self, code):
        return self.client.post(reverse("accounts:login_recovery"), {"code": code})

    def test_block_after_max_failed_attempts(self):
        user = self._start_pending()
        for index in range(3):
            response = self._post_recovery("ZZZZ-ZZZZ")
            self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertIsNotNone(user.recovery_blocked_until)
        self.assertGreater(user.recovery_blocked_until, timezone.now() + timedelta(minutes=14))
        self.assertInAuditLog("recovery_codes_blocked", username="recovery_user", result="failed")

    def test_blocked_attempt_rejected_and_audited(self):
        user = self._start_pending()
        for _ in range(3):
            self._post_recovery("ZZZZ-ZZZZ")
        user.refresh_from_db()
        blocked_until = user.recovery_blocked_until
        response = self._post_recovery(self.codes[0])
        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.recovery_blocked_until, blocked_until)
        used = user.recovery_codes.filter(used_at__isnull=False).count()
        self.assertEqual(used, 0)
        self.assertTrue(
            AuditEvent.objects.filter(event_code="login_failed", detail__step="recovery_blocked").exists()
        )

    def test_block_expires_and_allows_valid_code(self):
        user = self._start_pending()
        for _ in range(3):
            self._post_recovery("ZZZZ-ZZZZ")
        User.objects.filter(pk=user.pk).update(recovery_blocked_until=timezone.now() - timedelta(minutes=1))
        response = self._post_recovery(self.codes[0])
        self.assertRedirects(response, reverse("core:dashboard"), fetch_redirect_response=False)
        user.refresh_from_db()
        self.assertEqual(user.recovery_failed_count, 0)
        self.assertIsNone(user.recovery_blocked_until)

    def test_success_resets_counters(self):
        user = self._start_pending()
        self._post_recovery("ZZZZ-ZZZZ")
        user.refresh_from_db()
        self.assertEqual(user.recovery_failed_count, 1)
        response = self._post_recovery(self.codes[0])
        self.assertRedirects(response, reverse("core:dashboard"), fetch_redirect_response=False)
        user.refresh_from_db()
        self.assertEqual(user.recovery_failed_count, 0)
        self.assertIsNone(user.recovery_blocked_until)
        self.assertInAuditLog("recovery_codes_used", username="recovery_user")

    def test_recovery_code_single_use(self):
        user = self._start_pending()
        self._post_recovery(self.codes[0])
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"username": "recovery_user", "password": TEST_PASSWORD})
        response = self._post_recovery(self.codes[0])
        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.recovery_failed_count, 1)

    def test_generic_message_does_not_reveal_attempts(self):
        self._start_pending()
        response = self._post_recovery("ZZZZ-ZZZZ")
        self.assertContains(response, "غير صحيح")
        self.assertNotContains(response, "recovery_failed_count")
