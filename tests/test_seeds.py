import re
from io import StringIO
from pathlib import Path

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
            self.assertEqual(user.role.code, "sysadmin")
            self.assertTrue(user.must_change_password)
            with self.assertRaises(CommandError):
                call_command("seed_first_admin", stdout=StringIO())
        finally:
            for key in list(os.environ):
                if key.startswith("FIRST_ADMIN_"):
                    os.environ.pop(key)

    def test_first_admin_can_create_app_admin(self):
        call_command("seed_roles", stdout=StringIO())
        import os

        os.environ["FIRST_ADMIN_USERNAME"] = "chief"
        os.environ["FIRST_ADMIN_EMAIL"] = "chief@alsaqi.iq"
        os.environ["FIRST_ADMIN_FULL_NAME"] = "رئيس القسم"
        os.environ["FIRST_ADMIN_PASSWORD"] = TEST_PASSWORD
        try:
            call_command("seed_first_admin", stdout=StringIO())
            admin = User.objects.get(username="chief")
            self.assertTrue(admin.has_permission("users.manage"))
            sysadmin = User.objects.create_user(
                username="appadmin",
                email="appadmin@alsaqi.iq",
                full_name="مدير التطبيق",
                password=TEST_PASSWORD,
                role=Role.objects.get(code="sysadmin"),
            )
            self.assertTrue(sysadmin.has_permission("users.manage"))
        finally:
            for key in list(os.environ):
                if key.startswith("FIRST_ADMIN_"):
                    os.environ.pop(key)

    def test_advance_matrix(self):
        for _ in range(2):
            call_command("seed_roles", stdout=StringIO())
        actual = set(RolePermission.objects.filter(permission__code__startswith="advance.").values_list(
            "role__code", "permission__code"))
        expected = {(role, "advance." + action) for role in ("head", "supervisor")
                    for action in ("view", "approve_note", "send_note", "approve_closure")}
        self.assertEqual(actual, expected | {("auditor", "advance.view")})

    def test_correspondence_permissions_match_approved_spec_matrix(self):
        call_command("seed_roles", stdout=StringIO())
        actual = set(RolePermission.objects.filter(permission__code__startswith="correspondence.").values_list(
            "role__code", "permission__code"))
        actions = {
            "head": ("view", "register", "refer", "prepare", "review", "approve", "templates_manage"),
            "supervisor": ("view", "register", "refer", "prepare", "review"),
            "auditor": ("view", "register", "prepare"),
        }
        self.assertEqual(actual, {(role, "correspondence." + a) for role, granted in actions.items() for a in granted})

    def test_prd_9_2_has_a_correct_row_for_every_correspondence_permission(self):
        call_command("seed_roles", stdout=StringIO())
        prd = (Path(__file__).resolve().parents[1] / "docs/PRD-unified-audit-system-v0.7.md").read_text(encoding="utf-8")
        matrix = prd.split("### 9.2 ", 1)[1].split("### 9.3 ", 1)[0]
        roles = ("head", "supervisor", "auditor", "viewer", "sysadmin")
        rows = {}
        for line in matrix.splitlines():
            if found := re.search(r"`(correspondence\.\w+)`", line):
                cells = [cell.strip() for cell in line.strip("| ").split("|")][1:]
                rows[found[1]] = {role for role, cell in zip(roles, cells, strict=True) if cell != "❌"}
        granted = {}
        for role, code in RolePermission.objects.filter(permission__code__startswith="correspondence.").values_list(
            "role__code", "permission__code"
        ):
            granted.setdefault(code, set()).add(role)
        self.assertEqual(rows, granted)

    def test_bundle_permissions_match_prd_9_2_matrix(self):
        call_command("seed_roles", stdout=StringIO())
        granted = {
            (rp.role.code, rp.permission.code)
            for rp in RolePermission.objects.filter(permission__code__startswith="engagement.")
        }
        expected = {
            ("head", "engagement.create"),
            ("head", "engagement.view_all"),
            ("head", "engagement.export_bundle"),
            ("head", "engagement.bundle_full"),
            ("supervisor", "engagement.create"),
            ("supervisor", "engagement.view_all"),
            ("supervisor", "engagement.export_bundle"),
            ("auditor", "engagement.view_all"),
            ("auditor", "engagement.export_bundle"),
            ("viewer", "engagement.view_all"),
        }
        self.assertEqual(granted, expected)
        for code in ("viewer", "sysadmin", "auditee"):
            role = Role.objects.get(code=code)
            self.assertFalse(
                RolePermission.objects.filter(
                    role=role, permission__code__in=("engagement.export_bundle", "engagement.bundle_full")
                ).exists()
            )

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

    def test_health_permission_sysadmin_only(self):
        call_command("seed_roles", stdout=StringIO())
        sysadmin = Role.objects.get(code="sysadmin")
        self.assertTrue(
            RolePermission.objects.filter(role=sysadmin, permission__code="system.health_view").exists()
        )
        for code in ("head", "supervisor", "auditor", "viewer", "auditee"):
            role = Role.objects.get(code=code)
            self.assertFalse(
                RolePermission.objects.filter(role=role, permission__code="system.health_view").exists()
            )

    def test_retention_review_permission_head_supervisor_auditor_only(self):
        call_command("seed_roles", stdout=StringIO())
        for code in ("head", "supervisor", "auditor"):
            role = Role.objects.get(code=code)
            self.assertTrue(
                RolePermission.objects.filter(role=role, permission__code="retention.review").exists(),
                code,
            )
        for code in ("viewer", "sysadmin", "auditee"):
            role = Role.objects.get(code=code)
            self.assertFalse(
                RolePermission.objects.filter(role=role, permission__code="retention.review").exists(),
                code,
            )

    def test_retention_approve_destruction_permission_head_only(self):
        call_command("seed_roles", stdout=StringIO())
        head = Role.objects.get(code="head")
        self.assertTrue(
            RolePermission.objects.filter(role=head, permission__code="retention.approve_destruction").exists()
        )
        for code in ("supervisor", "auditor", "viewer", "sysadmin", "auditee"):
            role = Role.objects.get(code=code)
            self.assertFalse(
                RolePermission.objects.filter(role=role, permission__code="retention.approve_destruction").exists(),
                code,
            )

    def test_seed_roles_revokes_stale_grants(self):
        call_command("seed_roles", stdout=StringIO())
        viewer = Role.objects.get(code="viewer")
        manage_users = Permission.objects.get(code="users.manage")
        stale = RolePermission.objects.create(role=viewer, permission=manage_users)
        call_command("seed_roles", stdout=StringIO())
        self.assertFalse(RolePermission.objects.filter(pk=stale.pk).exists())
        self.assertTrue(
            RolePermission.objects.filter(
                role=viewer, permission__code="dashboard.view"
            ).exists(),
            "يجب أن تبقى منح مصفوفة الصلاحيات سليمة بعد سحب المنح القديمة",
        )

    def test_seed_roles_revocation_is_idempotent(self):
        call_command("seed_roles", stdout=StringIO())
        supervisor = Role.objects.get(code="supervisor")
        extra = Permission.objects.get(code="report.issue")
        RolePermission.objects.create(role=supervisor, permission=extra)
        call_command("seed_roles", stdout=StringIO())
        call_command("seed_roles", stdout=StringIO())
        granted = set(
            RolePermission.objects.filter(role=supervisor).values_list(
                "permission__code", flat=True
            )
        )
        self.assertEqual(granted, set([
            "auditlog.view", "universe.manage", "universe.view", "plan.manage", "plan.view",
            "engagement.create", "engagement.view_all", "engagement.export_bundle", "workpaper.execute", "workpaper.review",
            "workpaper.approve", "finding.write", "finding.approve", "finding.send_to_auditee",
            "reports.view_all", "report.review", "followup.update", "dashboard.view",
            "task.assign", "task.execute", "periodic_review.write", "retention.review",
            "rcm.author", "rcm.review", "sampling.execute",
            "advance.view", "advance.approve_note", "advance.send_note", "advance.approve_closure",
            "correspondence.view", "correspondence.register", "correspondence.refer", "correspondence.prepare",
            "correspondence.review",
        ]))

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
