from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import RecoveryCode, User
from apps.auditlog.models import AuditEvent

from tests.base import BaseUserTestCase
from tests.base import TEST_PASSWORD
from tests.base import make_user
from tests.base import totp_now


class MfaSetupViewTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user("fresh1", "auditor")

    def _login_password(self):
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"username": "fresh1", "password": TEST_PASSWORD})

    def _set_pending(self):
        session = self.client.session
        session["pending_user_id"] = str(self.user.id)
        session.save()

    def test_setup_generates_secret_and_renders_qr(self):
        self._login_password()
        response = self.client.get(reverse("accounts:mfa_setup"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data:image/svg+xml")
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.mfa_secret_encrypted)
        self.assertFalse(self.user.mfa_enabled)

    def test_setup_with_pending_user_in_session(self):
        self._set_pending()
        response = self.client.get(reverse("accounts:mfa_setup"))
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.mfa_secret_encrypted)

    def test_setup_redirects_enrolled_user(self):
        self._login_password()
        self.client.get(reverse("accounts:mfa_setup"))
        self.user.mfa_enabled_at = timezone.now()
        self.user.save(update_fields=["mfa_enabled_at"])
        response = self.client.get(reverse("accounts:mfa_setup"))
        self.assertEqual(response.status_code, 302)

    def test_successful_enrollment_rotates_recovery_codes(self):
        self._login_password()
        self.client.get(reverse("accounts:mfa_setup"))
        self.user.refresh_from_db()
        response = self.client.post(reverse("accounts:mfa_setup"), {"code": totp_now(self.user)})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "رموز الاسترداد")
        self.assertNotIn("pending_user_id", self.client.session)
        self.assertEqual(RecoveryCode.objects.filter(user=self.user, used_at__isnull=True).count(), 8)
        self.user.refresh_from_db()
        self.assertTrue(self.user.mfa_enabled)
        self.assertIsNotNone(self.user.totp_last_timestep)
        self.assertEqual(self.user.totp_failed_count, 0)
        self.assertInAuditLog("mfa_enrolled", username="fresh1")
        self.assertInAuditLog("recovery_codes_generated", username="fresh1")

    def test_invalid_code_increments_failures_and_blocks_after_limit(self):
        self._login_password()
        self.client.get(reverse("accounts:mfa_setup"))
        self.user.refresh_from_db()
        for _ in range(3):
            response = self.client.post(reverse("accounts:mfa_setup"), {"code": "000000"})
            self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.mfa_enabled)
        self.assertIsNotNone(self.user.totp_blocked_until)
        self.assertInAuditLog("totp_blocked", username="fresh1")

    def test_recovery_code_redirect_for_anonymous_without_pending(self):
        self.client.logout()
        response = self.client.get(reverse("accounts:mfa_setup"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(username="fresh1").exists())
