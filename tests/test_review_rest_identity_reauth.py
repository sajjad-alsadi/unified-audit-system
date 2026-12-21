"""التحقق من كلمة المرور الحالية في التغيير وتوليد رموز الاسترداد محدود، والتوليد يطلب TOTP (ن-07)."""
from django.urls import reverse

from apps.accounts.models import RecoveryCode
from apps.accounts.models import User

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class ReauthThrottleTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user("reauth1")
        enable_mfa(self.user)
        self.client.post(reverse("accounts:login"), {"username": "reauth1", "password": TEST_PASSWORD})
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(self.user)})

    def test_wrong_current_password_on_change_locks_after_limit(self):
        for _ in range(3):
            response = self.client.post(
                reverse("accounts:password_change"),
                {"old_password": "Wrong!Password1", "new_password1": "N3w!Passphrase#9", "new_password2": "N3w!Passphrase#9"},
            )
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_locked())
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertInAuditLog("account_locked", username="reauth1", result="failed")
        # الجلسة أُنهيت
        self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 302)

    def test_recovery_regeneration_requires_totp(self):
        before = set(RecoveryCode.objects.filter(user=self.user).values_list("code_hash", flat=True))
        response = self.client.post(reverse("accounts:mfa_recovery_codes"), {"current_password": TEST_PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(RecoveryCode.objects.filter(user=self.user).values_list("code_hash", flat=True)), before)
        User.objects.filter(pk=self.user.pk).update(totp_last_timestep=None)
        response = self.client.post(
            reverse("accounts:mfa_recovery_codes"),
            {"current_password": TEST_PASSWORD, "code": totp_now(self.user)},
        )
        self.assertNotEqual(set(RecoveryCode.objects.filter(user=self.user).values_list("code_hash", flat=True)), before)
        self.assertInAuditLog("recovery_codes_generated", username="reauth1")
