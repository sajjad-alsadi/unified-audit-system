"""حظر TOTP يُفحص على الصف المقفل، وبلوغه يُنهي الحالة المعلّقة فيلزم إعادة كلمة المرور (م-05، قرار س6.4)."""
from datetime import timedelta
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class TotpBlockTests(BaseUserTestCase):
    def _pending(self, username):
        user = make_user(username)
        enable_mfa(user)
        self.client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        return user

    def test_third_failure_clears_pending_and_requires_password_again(self):
        user = self._pending("blk1")
        for _ in range(3):
            response = self.client.post(reverse("accounts:login_totp"), {"code": "000000"})
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertNotIn("pending_user_id", self.client.session)
        # حتى بعد انتهاء الحظر لا يكمل الرمز الصحيح الدخول دون كلمة المرور
        User.objects.filter(pk=user.pk).update(totp_blocked_until=timezone.now() - timedelta(minutes=1))
        response = self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertFalse(AuditEvent.objects.filter(event_code="login_success", username_snapshot="blk1").exists())

    def test_block_is_checked_on_the_locked_row(self):
        user = self._pending("blk2")
        stale = User.objects.get(pk=user.pk)
        User.objects.filter(pk=user.pk).update(totp_blocked_until=timezone.now() + timedelta(minutes=10))
        with patch("apps.accounts.views._pending_user", return_value=stale):
            response = self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertFalse(AuditEvent.objects.filter(event_code="login_success", username_snapshot="blk2").exists())
        self.assertInAuditLog("totp_blocked", username="blk2", result="failed")

    def test_attempt_while_blocked_clears_pending(self):
        user = self._pending("blk3")
        User.objects.filter(pk=user.pk).update(totp_blocked_until=timezone.now() + timedelta(minutes=10))
        response = self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertNotIn("pending_user_id", self.client.session)
