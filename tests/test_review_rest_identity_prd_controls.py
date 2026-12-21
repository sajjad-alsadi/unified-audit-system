"""م-10: إشعار بالبريد عند تغيير كلمة المرور (PRD A19)، وإلزام التغيير عند الاشتباه مع إبطال الجلسات (PRD A14)."""
from django.core import mail
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.accounts.models import UserSession

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now

NEW_PASSWORD = "N3w!Changed#Passphrase"


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class PasswordChangeNotificationTests(BaseUserTestCase):
    def test_user_is_emailed_after_password_change(self):
        user = make_user("notify_pw")
        _login(self.client, "notify_pw")
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("accounts:password_change"),
                {"old_password": TEST_PASSWORD, "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD},
            )
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [user.email])
        self.assertNotIn(NEW_PASSWORD, mail.outbox[0].body)


class ForcePasswordChangeTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        make_user("fpc_admin", "sysadmin")
        self.target = make_user("fpc_target", "auditor")
        enable_mfa(self.target)
        UserSession.objects.create(session_key="target-session", user=self.target)
        _login(self.client, "fpc_admin")

    def test_admin_forces_change_and_invalidates_sessions(self):
        self.client.post(reverse("accounts:admin_user_force_password_change", args=[self.target.id]), {"reason": "suspected leak"})
        self.target.refresh_from_db()
        self.assertTrue(self.target.must_change_password)
        self.assertFalse(UserSession.objects.filter(user=self.target, invalidated_reason="").exists())
        event = self.assertInAuditLog("password_change_enforced", username="fpc_admin")
        self.assertEqual(event.detail["reason"], "suspected leak")

    def test_reason_is_required(self):
        self.client.post(reverse("accounts:admin_user_force_password_change", args=[self.target.id]), {"reason": ""})
        self.target.refresh_from_db()
        self.assertFalse(self.target.must_change_password)

    def test_requires_users_manage(self):
        make_user("fpc_plain", "auditor")
        _login(self.client, "fpc_plain")
        response = self.client.post(reverse("accounts:admin_user_force_password_change", args=[self.target.id]), {"reason": "x"})
        self.assertEqual(response.status_code, 403)
