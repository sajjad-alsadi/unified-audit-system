from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import AccessRequest
from apps.accounts.models import Permission
from apps.accounts.models import Role
from apps.accounts.models import RolePermission
from apps.accounts.models import User

from tests.base import BaseUserTestCase
from tests.base import TEST_PASSWORD
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


PRD_9_2_MATRIX = {
    "head": {
        "advance.view", "advance.approve_note", "advance.send_note", "advance.approve_closure",
        "auditlog.view", "universe.manage", "universe.view", "plan.manage", "plan.view",
        "engagement.create", "task.assign", "task.execute", "engagement.view_all",
        "engagement.export_bundle", "engagement.bundle_full",
        "workpaper.execute", "workpaper.review", "workpaper.approve",
        "finding.write", "finding.approve", "finding.send_to_auditee", "tolerance.approve",
        "report.approve", "reports.view_all", "report.create", "report.review", "report.issue",
        "report.distribute", "report.texts_manage", "report.import_run",
        "periodic_review.write", "followup.update", "dashboard.view", "retention.review",
        "retention.approve_destruction",
        "rcm.author", "rcm.review", "rcm.approve",
        "sampling.execute",
        "correspondence.view", "correspondence.register", "correspondence.refer", "correspondence.prepare",
        "correspondence.review", "correspondence.approve", "correspondence.templates_manage",
    },
    "supervisor": {
        "advance.view", "advance.approve_note", "advance.send_note", "advance.approve_closure",
        "auditlog.view", "universe.manage", "universe.view", "plan.manage", "plan.view",
        "engagement.create", "engagement.view_all", "engagement.export_bundle", "workpaper.execute", "workpaper.review",
        "workpaper.approve", "finding.write", "finding.approve", "finding.send_to_auditee",
        "reports.view_all", "report.review", "followup.update", "dashboard.view",
        "task.assign", "task.execute", "periodic_review.write", "retention.review",
        "rcm.author", "rcm.review", "sampling.execute",
        "correspondence.view", "correspondence.register", "correspondence.refer", "correspondence.prepare",
        "correspondence.review",
    },
    "auditor": {
        "advance.view",
        "universe.view", "engagement.view_all", "engagement.export_bundle", "workpaper.execute",
        "finding.write", "reports.view_all", "report.create", "followup.update",
        "dashboard.view", "task.execute", "periodic_review.write", "retention.review", "sampling.execute",
        "correspondence.view", "correspondence.register", "correspondence.prepare",
    },
    "viewer": {
        "universe.view", "plan.view", "engagement.view_all", "reports.view_all", "dashboard.view",
    },
    "sysadmin": {"users.manage", "mfa.reset", "settings.edit", "auditlog.view", "system.health_view"},
    "auditee": set(),
}


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class RoleMatrixTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_all_six_roles_match_prd_9_2(self):
        all_codes = set(Permission.objects.values_list("code", flat=True))
        self.assertEqual(set(PRD_9_2_MATRIX), {"head", "supervisor", "auditor", "viewer", "sysadmin", "auditee"})
        self.assertTrue(all_codes.issubset(set().union(*PRD_9_2_MATRIX.values())))
        for role_code, expected in PRD_9_2_MATRIX.items():
            granted = set(RolePermission.objects.filter(role__code=role_code).values_list("permission__code", flat=True))
            self.assertEqual(granted, expected, role_code)

    def test_head_never_holds_admin_permissions(self):
        for code in ("users.manage", "mfa.reset", "settings.edit"):
            self.assertFalse(
                RolePermission.objects.filter(role__code="head", permission__code=code).exists()
            )

    def test_reseeding_keeps_head_restricted(self):
        RolePermission.objects.get_or_create(
            role=Role.objects.get(code="head"), permission=Permission.objects.get(code="settings.edit")
        )
        SeedRoles().handle()
        self.assertFalse(
            RolePermission.objects.filter(role__code="head", permission__code="settings.edit").exists()
        )

    def test_mfa_reset_denied_for_users_manage_only_holder(self):
        head = make_user("chief_head", "head")
        target = make_user("mfa_target", "auditor")
        enable_mfa(target)
        _login(self.client, "chief_head")
        response = self.client.post(reverse("accounts:admin_user_mfa_reset", args=[target.id]), {"reason": "فقدان الجهاز"})
        self.assertEqual(response.status_code, 403)
        target.refresh_from_db()
        self.assertTrue(target.mfa_enabled)

    def test_mfa_reset_requires_reason(self):
        admin = make_user("reset_admin", "sysadmin")
        target = make_user("mfa_target2", "auditor")
        enable_mfa(target)
        _login(self.client, "reset_admin")
        response = self.client.post(reverse("accounts:admin_user_mfa_reset", args=[target.id]), {"reason": "  "})
        self.assertRedirects(response, reverse("accounts:admin_users"))
        target.refresh_from_db()
        self.assertTrue(target.mfa_enabled)

        response = self.client.post(reverse("accounts:admin_user_mfa_reset", args=[target.id]), {"reason": "فقدان الجهاز الموثق"})
        self.assertRedirects(response, reverse("accounts:admin_users"))
        target.refresh_from_db()
        self.assertFalse(target.mfa_enabled)
        event = self.assertInAuditLog("mfa_reset", username="reset_admin")
        self.assertEqual(event.detail.get("reason"), "فقدان الجهاز الموثق")

    def test_mfa_setup_blocked_attempt_with_valid_code_fails(self):
        from apps.accounts.models import RecoveryCode

        user = make_user("setup_block", "auditor")
        self.client.post(reverse("accounts:login"), {"username": "setup_block", "password": TEST_PASSWORD})
        self.client.get(reverse("accounts:mfa_setup"))
        user.refresh_from_db()
        for _ in range(3):
            self.client.post(reverse("accounts:mfa_setup"), {"code": "000000"})
        user.refresh_from_db()
        self.assertIsNotNone(user.totp_blocked_until)

        code = totp_now(user)
        response = self.client.post(reverse("accounts:mfa_setup"), {"code": code})
        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertFalse(user.mfa_enabled)
        self.assertEqual(RecoveryCode.objects.filter(user=user, used_at__isnull=True).count(), 0)
        self.assertInAuditLog("totp_blocked", username="setup_block", result="failed")


class AccountCreationSoDTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def _create_request_and_approve(self, target_username, requester, approver):
        _login(self.client, requester)
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {
                "request_type": "create_account",
                "target_username": target_username,
                "target_role": Role.objects.get(code="auditor").pk,
                "target_email": f"{target_username}@alsaqi.iq",
                "reference": "REF-SOD",
            },
        )
        row = AccessRequest.objects.latest("created_at")
        _login(self.client, approver)
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        return AccessRequest.objects.get(id=row.id)

    def _mark_executed(self, row, executor):
        _login(self.client, executor)
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        return AccessRequest.objects.get(id=row.id)

    def _create_payload(self, username):
        return {
            "username": username,
            "email": f"{username}@alsaqi.iq",
            "full_name": "مستخدم جديد",
            "role": Role.objects.get(code="auditor").pk,
            "division": "",
            "temporary_password": TEST_PASSWORD,
        }

    def test_requester_cannot_be_executor(self):
        make_user("sod_requester", "sysadmin")
        make_user("sod_approver", "sysadmin")
        row = self._create_request_and_approve("sod_user", "sod_requester", "sod_approver")
        row = self._mark_executed(row, "sod_requester")
        _login(self.client, "sod_requester")
        response = self.client.post(reverse("accounts:admin_user_create"), self._create_payload("sod_user"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="sod_user").exists())
        row.refresh_from_db()
        self.assertIsNone(row.executed_by)

    def test_executed_request_cannot_be_reused(self):
        make_user("sod_requester2", "sysadmin")
        make_user("sod_approver2", "sysadmin")
        make_user("sod_executor", "sysadmin")
        row = self._create_request_and_approve("sod_user2", "sod_requester2", "sod_approver2")
        row = self._mark_executed(row, "sod_executor")
        _login(self.client, "sod_executor")
        self.client.post(reverse("accounts:admin_user_create"), self._create_payload("sod_user2"))
        self.assertTrue(User.objects.filter(username="sod_user2").exists())
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {
                "request_type": "create_account",
                "target_username": "sod_user2",
                "target_role": Role.objects.get(code="auditor").pk,
                "target_email": "sod_user2_second@alsaqi.iq",
                "reference": "REF-SOD-2",
            },
        )
        row2 = AccessRequest.objects.latest("created_at")
        _login(self.client, "sod_approver2")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row2.id]), {"decision": "approve"})
        _login(self.client, "sod_executor")
        response = self.client.post(reverse("accounts:admin_user_create"), self._create_payload("sod_user2"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username="sod_user2").count(), 1)

    def test_executor_is_the_logged_creator(self):
        make_user("sod_requester3", "sysadmin")
        make_user("sod_approver3", "sysadmin")
        make_user("sod_executor3", "sysadmin")
        row = self._create_request_and_approve("sod_user3", "sod_requester3", "sod_approver3")
        row = self._mark_executed(row, "sod_executor3")
        _login(self.client, "sod_executor3")
        self.client.post(reverse("accounts:admin_user_create"), self._create_payload("sod_user3"))
        row.refresh_from_db()
        self.assertEqual(row.executed_by, User.objects.get(username="sod_executor3"))
        self.assertNotEqual(row.approved_by, row.executed_by)
        self.assertNotEqual(row.requested_by, row.executed_by)
        self.assertInAuditLog("user_created", username="sod_executor3")

    def test_user_created_audit_inside_atomic_metadata(self):
        make_user("sod_requester4", "sysadmin")
        make_user("sod_approver4", "sysadmin")
        make_user("sod_executor4", "sysadmin")
        row = self._create_request_and_approve("sod_user4", "sod_requester4", "sod_approver4")
        row = self._mark_executed(row, "sod_executor4")
        _login(self.client, "sod_executor4")
        self.client.post(reverse("accounts:admin_user_create"), self._create_payload("sod_user4"))
        self.assertEqual(AccessRequest.objects.get(id=row.id).status, AccessRequest.STATUS_EXECUTED)

    def test_full_sod_scenario_requester_approver_executor_and_intruder(self):
        """سيناريو فصل المهام الكامل: A يقدم، B يعتمد، C ينفذ، D يُرفض، وexecuted_by يبقى C."""
        make_user("sod_a", "sysadmin")
        make_user("sod_b", "sysadmin")
        make_user("sod_c", "sysadmin")
        make_user("sod_d", "sysadmin")
        target = "sod_abcd_user"
        requester_id = User.objects.get(username="sod_a").id
        approver_id = User.objects.get(username="sod_b").id
        executor_id = User.objects.get(username="sod_c").id

        _login(self.client, "sod_a")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {
                "request_type": "create_account",
                "target_username": target,
                "target_role": Role.objects.get(code="auditor").pk,
                "target_email": f"{target}@alsaqi.iq",
                "reference": "REF-ABCD",
            },
        )
        row = AccessRequest.objects.latest("created_at")
        self.assertEqual(row.requested_by_id, requester_id)

        _login(self.client, "sod_b")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertEqual(row.approved_by_id, approver_id)

        _login(self.client, "sod_c")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        self.assertEqual(row.executed_by_id, executor_id)

        _login(self.client, "sod_d")
        response = self.client.post(reverse("accounts:admin_user_create"), self._create_payload(target))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username=target).exists())
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        self.assertEqual(row.executed_by_id, executor_id)

        _login(self.client, "sod_c")
        response = self.client.post(reverse("accounts:admin_user_create"), self._create_payload(target))
        self.assertRedirects(response, reverse("accounts:admin_users"))
        self.assertTrue(User.objects.filter(username=target).exists())
        row.refresh_from_db()
        self.assertEqual(row.executed_by_id, executor_id)
        self.assertNotEqual(row.approved_by_id, executor_id)
        self.assertNotEqual(row.requested_by_id, executor_id)

        event = self.assertInAuditLog("user_created", username="sod_c")
        self.assertEqual(event.detail.get("target"), target)

    def test_mfa_reset_reason_over_500_chars_rejected_server_side(self):
        from apps.accounts.models import RecoveryCode
        from apps.auditlog.models import AuditEvent

        make_user("reset_admin_long", "sysadmin")
        target = make_user("mfa_target_long", "auditor")
        enable_mfa(target)
        _login(self.client, "reset_admin_long")
        response = self.client.post(
            reverse("accounts:admin_user_mfa_reset", args=[target.id]),
            {"reason": "س" * 501},
        )
        self.assertRedirects(response, reverse("accounts:admin_users"))
        target.refresh_from_db()
        self.assertTrue(target.mfa_enabled)
        self.assertEqual(RecoveryCode.objects.filter(user=target, used_at__isnull=True).count(), 8)
        self.assertFalse(AuditEvent.objects.filter(event_code="mfa_reset").exists())

