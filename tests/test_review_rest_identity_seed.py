"""إعادة زرع مصفوفة الصلاحيات تسجّل كل منح وسحب في سجل التدقيق، وإنشاء المدير الأول يُسجَّل (ن-03، PRD D4/A15)."""
import os
from io import StringIO
from unittest import mock

from django.core.management import call_command

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import Permission
from apps.accounts.models import Role
from apps.accounts.models import RolePermission
from apps.auditlog.models import AuditEvent

from tests.base import BaseUserTestCase


class SeedRolesAuditTests(BaseUserTestCase):
    def test_revoked_grant_is_recorded(self):
        SeedRoles().handle()
        role = Role.objects.get(code="viewer")
        extra = Permission.objects.exclude(code__in=RolePermission.objects.filter(role=role).values("permission__code")).first()
        RolePermission.objects.create(role=role, permission=extra)
        SeedRoles(stdout=StringIO()).handle()
        event = AuditEvent.objects.filter(event_code="role_permissions_seeded").order_by("-created_at").first()
        self.assertIsNotNone(event)
        self.assertIn(f"viewer:{extra.code}", event.detail["revoked"])

    def test_no_event_when_nothing_changes(self):
        SeedRoles().handle()
        before = AuditEvent.objects.filter(event_code="role_permissions_seeded").count()
        SeedRoles(stdout=StringIO()).handle()
        self.assertEqual(AuditEvent.objects.filter(event_code="role_permissions_seeded").count(), before)

    def test_seed_rolls_back_when_audit_fails(self):
        SeedRoles().handle()
        role = Role.objects.get(code="viewer")
        extra = Permission.objects.exclude(code__in=RolePermission.objects.filter(role=role).values("permission__code")).first()
        RolePermission.objects.create(role=role, permission=extra)
        with mock.patch("apps.accounts.management.commands.seed_roles.record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                SeedRoles(stdout=StringIO()).handle()
        self.assertTrue(RolePermission.objects.filter(role=role, permission=extra).exists())


class FirstAdminAuditTests(BaseUserTestCase):
    def test_first_admin_creation_is_recorded(self):
        SeedRoles().handle()
        env = {
            "FIRST_ADMIN_USERNAME": "first_admin",
            "FIRST_ADMIN_EMAIL": "first_admin@alsaqi.iq",
            "FIRST_ADMIN_FULL_NAME": "First Admin",
            "FIRST_ADMIN_PASSWORD": "F1rst!Admin#Passw0rd",
        }
        with mock.patch.dict(os.environ, env):
            call_command("seed_first_admin", stdout=StringIO())
        self.assertInAuditLog("first_admin_created", username="system")
