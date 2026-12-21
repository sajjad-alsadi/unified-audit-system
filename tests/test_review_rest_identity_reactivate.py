"""إعادة تفعيل حساب تمر بطلب وصول معتمد من جهة أخرى ويُشعَر صاحبه، ولا يعيد مدير النظام ضبط MFA لنفسه (ن-02، PRD A5/A15)."""
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import AccessRequest
from apps.accounts.models import User
from apps.notifications.models import Notification

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class ReactivationTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        for name in ("ra_requester", "ra_approver", "ra_executor"):
            make_user(name, "sysadmin")
        make_user("ra_head", "head")
        self.target = make_user("ra_target", "auditor")
        User.objects.filter(pk=self.target.pk).update(is_active=False)

    def _approved_request(self):
        _login(self.client, "ra_requester")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {"request_type": AccessRequest.TYPE_REACTIVATE_ACCOUNT, "target_username": "ra_target", "reference": "REF-RA"},
        )
        row = AccessRequest.objects.get(target_username="ra_target")
        _login(self.client, "ra_approver")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        return row

    def test_activation_without_approved_request_is_refused(self):
        _login(self.client, "ra_executor")
        self.client.post(reverse("accounts:admin_user_activate", args=[self.target.id]))
        self.assertFalse(User.objects.get(pk=self.target.pk).is_active)

    def test_activation_with_approved_request_by_third_party(self):
        row = self._approved_request()
        _login(self.client, "ra_executor")
        self.client.post(reverse("accounts:admin_user_activate", args=[self.target.id]))
        self.assertTrue(User.objects.get(pk=self.target.pk).is_active)
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        self.assertEqual(row.executed_by.username, "ra_executor")
        self.assertInAuditLog("user_activated", username="ra_executor")
        self.assertTrue(Notification.objects.filter(target_type="user", target_id=str(self.target.id)).exists())

    def test_approver_cannot_execute_reactivation(self):
        self._approved_request()
        self.client.post(reverse("accounts:admin_user_activate", args=[self.target.id]))
        self.assertFalse(User.objects.get(pk=self.target.pk).is_active)

    def test_reactivation_also_runs_from_request_queue(self):
        row = self._approved_request()
        _login(self.client, "ra_executor")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        self.assertTrue(User.objects.get(pk=self.target.pk).is_active)


class MfaSelfResetTests(BaseUserTestCase):
    def test_admin_cannot_reset_own_mfa(self):
        SeedRoles().handle()
        admin = make_user("mfa_self", "sysadmin")
        _login(self.client, "mfa_self")
        self.client.post(reverse("accounts:admin_user_mfa_reset", args=[admin.id]), {"reason": "lost phone"})
        self.assertTrue(User.objects.get(pk=admin.pk).mfa_enabled)
