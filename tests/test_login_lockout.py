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
