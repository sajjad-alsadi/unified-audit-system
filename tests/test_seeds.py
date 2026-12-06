from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts.models import Permission
from apps.accounts.models import Role
from apps.accounts.models import RolePermission
from apps.accounts.models import User

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase


class SeedTests(BaseUserTestCase):
    def test_seed_roles_idempotent(self):
        call_command("seed_roles", stdout=StringIO())
        call_command("seed_roles", stdout=StringIO())
        self.assertEqual(Role.objects.count(), 6)

    def test_seed_first_admin_once_only(self):
        call_command("seed_roles", stdout=StringIO())
        import os

        os.environ["FIRST_ADMIN_USERNAME"] = "chief"
        os.environ["FIRST_ADMIN_EMAIL"] = "chief@alsaqi.iq"
        os.environ["FIRST_ADMIN_FULL_NAME"] = "رئيس القسم"
        os.environ["FIRST_ADMIN_PASSWORD"] = TEST_PASSWORD
        try:
            call_command("seed_first_admin", stdout=StringIO())
            user = User.objects.get(username="chief")
            self.assertEqual(user.role.code, "head")
            self.assertTrue(user.must_change_password)
            with self.assertRaises(CommandError):
                call_command("seed_first_admin", stdout=StringIO())
        finally:
            for key in list(os.environ):
                if key.startswith("FIRST_ADMIN_"):
                    os.environ.pop(key)

    def test_universe_permissions_match_prd_9_2_matrix(self):
        call_command("seed_roles", stdout=StringIO())
        granted = {
            (rp.role.code, rp.permission.code)
            for rp in RolePermission.objects.filter(permission__code__startswith="universe.")
        }
        expected = {
            ("head", "universe.manage"),
            ("head", "universe.view"),
            ("supervisor", "universe.manage"),
            ("supervisor", "universe.view"),
            ("auditor", "universe.view"),
            ("viewer", "universe.view"),
        }
        self.assertEqual(granted, expected)
        for code in ("sysadmin", "auditee"):
            role = Role.objects.get(code=code)
            self.assertFalse(
                RolePermission.objects.filter(role=role, permission__code__startswith="universe.").exists()
            )
        self.assertFalse(Permission.objects.filter(code="universe.assess").exists())

    def test_task_permissions_match_approved_spec_matrix(self):
        call_command("seed_roles", stdout=StringIO())
        granted = {
            (rp.role.code, rp.permission.code)
            for rp in RolePermission.objects.filter(permission__code__startswith="task.")
        }
        expected = {
            ("head", "task.assign"),
            ("head", "task.execute"),
            ("supervisor", "task.assign"),
            ("supervisor", "task.execute"),
            ("auditor", "task.execute"),
        }
        self.assertEqual(granted, expected)
        for code in ("viewer", "sysadmin", "auditee"):
            role = Role.objects.get(code=code)
            self.assertFalse(
                RolePermission.objects.filter(role=role, permission__code__startswith="task.").exists()
            )
        self.assertFalse(Permission.objects.filter(code="task.delete").exists())

    def test_plan_permissions_match_approved_spec_matrix(self):
        call_command("seed_roles", stdout=StringIO())
        granted = {
            (rp.role.code, rp.permission.code)
            for rp in RolePermission.objects.filter(permission__code__startswith="plan.")
        }
        expected = {
            ("head", "plan.manage"),
            ("head", "plan.view"),
            ("supervisor", "plan.manage"),
            ("supervisor", "plan.view"),
            ("viewer", "plan.view"),
        }
        self.assertEqual(granted, expected)
        for code in ("auditor", "sysadmin", "auditee"):
            role = Role.objects.get(code=code)
            self.assertFalse(
                RolePermission.objects.filter(role=role, permission__code__startswith="plan.").exists()
            )
        self.assertFalse(Permission.objects.filter(code="plan.prepare").exists())

    def test_report_permissions_match_approved_spec_matrix(self):
        call_command("seed_roles", stdout=StringIO())
        granted = {
            (rp.role.code, rp.permission.code)
            for rp in RolePermission.objects.filter(permission__code__startswith="report.")
        }
        expected = {
            ("head", "report.approve"),
            ("head", "report.create"),
            ("head", "report.distribute"),
            ("head", "report.import_run"),
            ("head", "report.issue"),
            ("head", "report.review"),
            ("head", "report.texts_manage"),
            ("supervisor", "report.review"),
            ("auditor", "report.create"),
        }
        self.assertEqual(granted, expected)
        for code in ("viewer", "sysadmin", "auditee"):
            role = Role.objects.get(code=code)
            self.assertFalse(
                RolePermission.objects.filter(role=role, permission__code__startswith="report.").exists()
            )
        self.assertFalse(Permission.objects.filter(code="report.delete").exists())
