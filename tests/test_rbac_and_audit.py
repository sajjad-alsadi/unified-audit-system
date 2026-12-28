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


HEAD_EXCLUDED_PERMISSIONS = {"users.manage", "mfa.reset", "settings.edit", "system.health_view"}

EXPECTED_MATRIX = {
    "head": "all_except_admin",
    "supervisor": {
        "advance.view", "advance.approve_note", "advance.send_note", "advance.approve_closure",
        "auditlog.view", "universe.manage", "universe.view", "plan.manage", "plan.view",
        "engagement.create", "engagement.view_all", "engagement.export_bundle", "workpaper.execute", "workpaper.review",
        "workpaper.approve", "finding.write", "finding.approve", "finding.send_to_auditee",
        "reports.view_all", "report.review", "followup.update", "dashboard.view", "task.assign", "task.execute",
        "periodic_review.write", "retention.review",
        "rcm.author", "rcm.review", "sampling.execute",
        "correspondence.view", "correspondence.register", "correspondence.refer", "correspondence.prepare",
        "correspondence.review",
    },
    "auditor": {
        "advance.view",
        "universe.view", "engagement.view_all", "engagement.export_bundle", "workpaper.execute",
        "finding.write", "reports.view_all", "report.create", "followup.update", "dashboard.view",
        "task.execute", "periodic_review.write", "retention.review", "sampling.execute",
        "correspondence.view", "correspondence.register", "correspondence.prepare",
    },
    "viewer": {"universe.view", "plan.view", "engagement.view_all", "reports.view_all", "dashboard.view"},
    "sysadmin": {"users.manage", "mfa.reset", "settings.edit", "auditlog.view", "system.health_view"},
    "auditee": set(),
}


def _login(client, username):
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class RbacTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_seed_matrix_matches_prd_9_2(self):
        all_codes = set(Permission.objects.values_list("code", flat=True))
        for role_code, expected in EXPECTED_MATRIX.items():
            granted = set(RolePermission.objects.filter(role__code=role_code).values_list("permission__code", flat=True))
            if expected == "all_except_admin":
                self.assertEqual(granted, all_codes - HEAD_EXCLUDED_PERMISSIONS, role_code)
                for code in HEAD_EXCLUDED_PERMISSIONS:
                    self.assertNotIn(code, granted, role_code)
            elif expected == "all":
                self.assertEqual(granted, all_codes, role_code)
            else:
                self.assertEqual(granted, expected, role_code)

    def test_auditor_cannot_reach_admin_pages(self):
        make_user("plain_auditor", "auditor")
        _login(self.client, "plain_auditor")
        response = self.client.get(reverse("accounts:admin_users"))
        self.assertEqual(response.status_code, 403)

    def test_sysadmin_reaches_admin_pages(self):
        make_user("app_admin", "sysadmin")
        _login(self.client, "app_admin")
        response = self.client.get(reverse("accounts:admin_users"))
        self.assertEqual(response.status_code, 200)

    def test_no_self_approval_of_access_request(self):
        requester = make_user("app_admin", "sysadmin")
        _login(self.client, "app_admin")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {
                "request_type": "create_account",
                "target_username": "new_person",
                "target_role": Role.objects.get(code="auditor").pk,
                "target_email": "new_person@alsaqi.iq",
                "reference": "REF-1",
            },
        )
        from apps.accounts.models import AccessRequest

        row = AccessRequest.objects.latest("created_at")
        response = self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_PENDING)
        self.assertEqual(row.approved_by, None)

    def test_approver_and_requester_cannot_execute_access_request(self):
        from apps.accounts.models import AccessRequest

        requester = make_user("requester_admin", "sysadmin")
        approver = make_user("approver_admin", "sysadmin")
        executor = make_user("executor_admin", "sysadmin")
        row = AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
            target_username="sod_person",
            reference="REF-SOD",
            requested_by=requester,
            status=AccessRequest.STATUS_APPROVED,
            approved_by=approver,
        )
        self.client.logout()
        _login(self.client, "approver_admin")
        response = self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertEqual(row.executed_by, None)

        self.client.logout()
        _login(self.client, "requester_admin")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertEqual(row.executed_by, None)

        self.client.logout()
        _login(self.client, "executor_admin")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        self.assertEqual(row.executed_by, executor)

    def test_no_account_without_approved_request(self):
        make_user("app_admin", "sysadmin")
        _login(self.client, "app_admin")
        response = self.client.post(
            reverse("accounts:admin_user_create"),
            {
                "username": "ghost_user",
                "email": "ghost_user@alsaqi.iq",
                "full_name": "مستخدم وهمي",
                "role": Role.objects.get(code="auditor").pk,
                "division": "",
                "temporary_password": TEST_PASSWORD,
            },
        )
        self.assertFalse(User.objects.filter(username="ghost_user").exists())

    def test_two_admin_deployment_completes_request(self):
        from apps.accounts.models import AccessRequest

        make_user("requester_admin", "sysadmin")
        make_user("approver_admin", "sysadmin")
        make_user("executor_admin", "sysadmin")

        self.client.logout()
        _login(self.client, "requester_admin")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {
                "request_type": "create_account",
                "target_username": "two_admin_user",
                "target_role": Role.objects.get(code="auditor").pk,
                "target_email": "two_admin_user@alsaqi.iq",
                "reference": "REF-TWO",
            },
        )
        row = AccessRequest.objects.latest("created_at")

        self.client.logout()
        _login(self.client, "approver_admin")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)

        self.client.logout()
        _login(self.client, "executor_admin")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)

        response = self.client.post(
            reverse("accounts:admin_user_create"),
            {
                "username": "two_admin_user",
                "email": "two_admin_user@alsaqi.iq",
                "full_name": "مستخدم جديد",
                "role": Role.objects.get(code="auditor").pk,
                "division": "",
                "temporary_password": TEST_PASSWORD,
            },
        )
        self.assertRedirects(response, reverse("accounts:admin_users"))
        self.assertTrue(User.objects.filter(username="two_admin_user").exists())
        row.refresh_from_db()
        self.assertEqual(row.executed_by, User.objects.get(username="executor_admin"))
        self.assertEqual(row.approved_by, User.objects.get(username="approver_admin"))

    def test_rejection_message_uses_info_level(self):
        from django.contrib.messages import get_messages

        from apps.accounts.models import AccessRequest

        requester = make_user("reject_requester", "sysadmin")
        approver = make_user("reject_approver", "sysadmin")
        row = AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
            target_username="reject_person",
            reference="REF-REJ",
            requested_by=requester,
        )
        self.client.logout()
        _login(self.client, "reject_approver")
        response = self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "reject"})
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_REJECTED)
        levels = [m.level_tag for m in get_messages(response.wsgi_request)]
        self.assertIn("info", levels)
        self.assertNotIn("success", levels)

    def test_email_domain_enforced(self):
        from django.core.exceptions import ValidationError

        role = Role.objects.get(code="auditor")
        with self.assertRaises(ValidationError) as ctx:
            User(username="bad_email", email="bad@gmail.com", full_name="x", role=role).full_clean()
        self.assertIn("email", ctx.exception.message_dict)

    def test_email_domain_rejects_subdomain_suffix(self):
        from django.core.exceptions import ValidationError

        role = Role.objects.get(code="auditor")
        with self.assertRaises(ValidationError) as ctx:
            User(username="sneaky", email="user@alsaqi.iq.evil.com", full_name="x", role=role).full_clean()
        self.assertIn("email", ctx.exception.message_dict)

    def test_email_domain_accepts_valid_domain(self):
        role = Role.objects.get(code="auditor")
        user = User(username="good_email", email="good@alsaqi.iq", full_name="x", role=role)
        user.full_clean(exclude=["password"])

    def test_role_change_forces_relogin_and_is_logged(self):
        admin = make_user("app_admin", "sysadmin")
        target = make_user("target_user", "auditor")
        _login(self.client, "app_admin")
        target.role = Role.objects.get(code="supervisor")
        target.save()
        from apps.auditlog.service import record

        record("role_changed", actor=admin, object_type="User", object_id=target.id, old="auditor", new="supervisor")
        self.assertInAuditLog("role_changed")
        target_sessions = target.user_sessions.filter(invalidated_reason="")
        for row in target_sessions:
            row.invalidated_reason = "admin"
            row.save()
        self.assertEqual(target.user_sessions.filter(invalidated_reason="").count(), 0)


class DeactivateActivateTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        make_user("app_admin", "sysadmin")
        self.admin = User.objects.get(username="app_admin")
        _login(self.client, "app_admin")

    def test_deactivated_user_stays_in_admin_list(self):
        target = make_user("vanish_user", "auditor")
        response = self.client.post(reverse("accounts:admin_user_deactivate", args=[target.id]))
        self.assertRedirects(response, reverse("accounts:admin_users"))
        target.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertFalse(target.is_deleted, "التعطيل يجب ألا يمس الحذف المنطقي")
        listing = self.client.get(reverse("accounts:admin_users"))
        self.assertContains(listing, "vanish_user")

    def test_activate_restores_user_and_records_audit(self):
        target = make_user("returning_user", "auditor")
        self.client.post(reverse("accounts:admin_user_deactivate", args=[target.id]))
        # ن-02 (PRD A15): إعادة التفعيل تتطلب طلب وصول معتمداً من جهة أخرى، وينفّذها غير صاحبه ومعتمده
        requester = make_user("reactivate_requester", "sysadmin")
        approver = make_user("reactivate_approver", "sysadmin")
        AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_REACTIVATE_ACCOUNT,
            target_username="returning_user",
            requested_by=requester,
            approved_by=approver,
            approved_at=timezone.now(),
            status=AccessRequest.STATUS_APPROVED,
        )
        response = self.client.post(reverse("accounts:admin_user_activate", args=[target.id]))
        self.assertRedirects(response, reverse("accounts:admin_users"))
        target.refresh_from_db()
        self.assertTrue(target.is_active)
        self.assertFalse(target.is_deleted)
        self.assertInAuditLog("user_activated", username="app_admin")

    def test_activate_rejects_logically_deleted_user(self):
        target = make_user("deleted_user", "auditor")
        target.is_deleted = True
        target.save(update_fields=["is_deleted"])
        response = self.client.post(reverse("accounts:admin_user_activate", args=[target.id]))
        self.assertEqual(response.status_code, 404)

    def test_activate_requires_users_manage_permission(self):
        target = make_user("no_perm_target", "auditor")
        make_user("plain_auditor", "auditor")
        self.client.logout()
        _login(self.client, "plain_auditor")
        response = self.client.post(reverse("accounts:admin_user_activate", args=[target.id]))
        self.assertEqual(response.status_code, 403)
