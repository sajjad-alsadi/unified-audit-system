"""فصل المهام في طلبات الوصول (م-54، PRD 9.2/9.3 وA15): المستهدف لا يعتمد طلبه ولا ينفّذه، ولا تُمنح توليفات تخالف
فصل الإدارة عن محتوى التدقيق، ولا يُنشأ مستخدم مميز (superuser) خارج التطوير."""
from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import AccessRequest
from apps.accounts.models import Permission
from apps.accounts.models import Role
from apps.accounts.models import RolePermission
from apps.accounts.models import User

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


class AccessRequestSodTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.a = make_user("sod_a", "sysadmin")
        self.b = make_user("sod_b", "sysadmin")
        self.c = make_user("sod_c", "sysadmin")

    def _request(self, target, perm_code, *, approved_by=None):
        return AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_GRANT_PERMISSION,
            target_username=target,
            target_permission=Permission.objects.get(code=perm_code),
            requested_by=self.a,
            approved_by=approved_by,
            approved_at=timezone.now() if approved_by else None,
            status=AccessRequest.STATUS_APPROVED if approved_by else AccessRequest.STATUS_PENDING,
        )

    def test_target_cannot_approve_own_request(self):
        row = self._request("sod_b", "auditlog.view")
        _login(self.client, "sod_b")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_PENDING)

    def test_target_cannot_execute_own_request(self):
        row = AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CHANGE_ROLE,
            target_username="sod_c",
            target_role=Role.objects.get(code="head"),
            requested_by=self.a,
            approved_by=self.b,
            approved_at=timezone.now(),
            status=AccessRequest.STATUS_APPROVED,
        )
        _login(self.client, "sod_c")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertEqual(User.objects.get(username="sod_c").role.code, "sysadmin")

    def test_audit_content_permission_cannot_be_granted_to_sysadmin_role(self):
        make_user("sod_target", "sysadmin")
        row = self._request("sod_target", "finding.approve", approved_by=self.b)
        _login(self.client, "sod_c")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertFalse(RolePermission.objects.filter(role__code="sysadmin", permission__code="finding.approve").exists())

    def test_admin_permission_cannot_be_granted_to_audit_role(self):
        make_user("sod_auditor", "auditor")
        row = self._request("sod_auditor", "users.manage", approved_by=self.b)
        _login(self.client, "sod_c")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        self.assertFalse(RolePermission.objects.filter(role__code="auditor", permission__code="users.manage").exists())


class SuperuserCreationTests(BaseUserTestCase):
    def test_create_superuser_refused_outside_debug(self):
        with self.assertRaises(ValueError):
            User.objects.create_superuser("root_user", "root_user@alsaqi.iq", "Root", "R00t!Passphrase#1")
        self.assertFalse(User.objects.filter(username="root_user").exists())
