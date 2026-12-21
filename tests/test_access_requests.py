from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import AccessRequest
from apps.accounts.models import Permission
from apps.accounts.models import Role
from apps.accounts.models import RolePermission
from apps.accounts.models import User
from apps.accounts.models import UserPermission
from apps.accounts.models import UserSession
from apps.auditlog.models import AuditEvent

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


def _make_request(requester, **extra):
    defaults = dict(
        request_type=AccessRequest.TYPE_CHANGE_ROLE,
        target_username="target_user",
        reference="REF-A3",
        requested_by=requester,
        status=AccessRequest.STATUS_APPROVED,
    )
    defaults.update(extra)
    return AccessRequest.objects.create(**defaults)


def _approved_flow(client, requester_username, approver_username, executor_username, post_data):
    make_user(requester_username, "sysadmin")
    make_user(approver_username, "sysadmin")
    make_user(executor_username, "sysadmin")
    make_user("target_user", "viewer")

    _login(client, requester_username)
    client.post(reverse("accounts:admin_access_requests"), post_data)
    row = AccessRequest.objects.latest("created_at")

    client.logout()
    _login(client, approver_username)
    client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
    row.refresh_from_db()
    assert row.status == AccessRequest.STATUS_APPROVED, "لم يُعتمد الطلب في تهيئة الاختبار"

    client.logout()
    _login(client, executor_username)
    return row


class ChangeRoleExecutionTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_approved_change_role_request_changes_role_for_real(self):
        row = _approved_flow(
            self.client,
            "req_admin",
            "appr_admin",
            "exec_admin",
            {
                "request_type": "change_role",
                "target_username": "target_user",
                "target_role": Role.objects.get(code="auditor").pk,
                "reference": "REF-ROLE",
            },
        )
        response = self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        target = User.objects.get(username="target_user")
        self.assertEqual(target.role.code, "auditor")
        event = AuditEvent.objects.filter(
            event_code="access_request_executed", object_id=str(row.id)
        ).first()
        self.assertIsNotNone(event)
        self.assertEqual(event.detail.get("old_role"), "viewer")
        self.assertEqual(event.detail.get("new_role"), "auditor")

    def test_change_role_invalidates_target_sessions(self):
        row = _approved_flow(
            self.client,
            "req_admin",
            "appr_admin",
            "exec_admin",
            {
                "request_type": "change_role",
                "target_username": "target_user",
                "target_role": Role.objects.get(code="auditor").pk,
                "reference": "REF-ROLE-SESSION",
            },
        )
        target = User.objects.get(username="target_user")
        session = UserSession.objects.create(session_key="target-role-session", user=target)
        response = self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        self.assertEqual(response.status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.invalidated_reason, UserSession.REASON_ADMIN)

    def test_change_role_requires_target_role_in_form(self):
        make_user("req_admin", "sysadmin")
        _login(self.client, "req_admin")
        response = self.client.post(
            reverse("accounts:admin_access_requests"),
            {"request_type": "change_role", "target_username": "target_user"},
        )
        row = AccessRequest.objects.filter(target_username="target_user").first()
        self.assertIsNone(row)
        self.assertContains(response, "الدور المطلوب", status_code=200)

    def test_change_role_to_auditee_without_entity_rejected(self):
        row = _approved_flow(
            self.client,
            "req_admin",
            "appr_admin",
            "exec_admin",
            {
                "request_type": "change_role",
                "target_username": "target_user",
                "target_role": Role.objects.get(code="auditee").pk,
                "reference": "REF-ROLE",
            },
        )
        response = self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertIsNone(row.executed_by)
        target = User.objects.get(username="target_user")
        self.assertEqual(target.role.code, "viewer")


class GrantPermissionExecutionTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_approved_grant_permission_is_given_to_the_target_user_only(self):
        row = _approved_flow(
            self.client,
            "req_admin",
            "appr_admin",
            "exec_admin",
            {
                "request_type": "grant_permission",
                "target_username": "target_user",
                "target_permission": Permission.objects.get(code="finding.approve").pk,
                "reference": "REF-GRANT",
            },
        )
        target = User.objects.get(username="target_user")
        same_role_peer = make_user("target_user_second", "viewer")
        self.assertFalse(target.has_permission("finding.approve"))
        response = self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        # المنح للمستخدم وحده: دوره لا يتغير، وزميله في الدور نفسه لا يكتسب الصلاحية
        self.assertFalse(
            RolePermission.objects.filter(role__code="viewer", permission__code="finding.approve").exists()
        )
        grant = UserPermission.objects.get(user=target, permission__code="finding.approve")
        self.assertEqual(grant.access_request_id, row.id)
        self.assertEqual(grant.granted_by.username, "exec_admin")
        self.assertTrue(User.objects.get(pk=target.pk).has_permission("finding.approve"))
        self.assertFalse(User.objects.get(pk=same_role_peer.pk).has_permission("finding.approve"))
        event = AuditEvent.objects.filter(
            event_code="access_request_executed", object_id=str(row.id)
        ).first()
        self.assertIsNotNone(event)
        self.assertEqual(event.detail.get("permission"), "finding.approve")
        self.assertEqual(event.detail.get("role"), "viewer")
        self.assertEqual(event.detail.get("scope"), "user")
        self.assertEqual(event.detail.get("target_user_id"), str(target.id))
        self.assertEqual(event.actor.username, "exec_admin")

    def test_direct_grant_reaches_navigation_notifications_and_auditor_choices(self):
        from apps.core.navigation import _allowed_codes
        from apps.notifications.service import _users_with_permission

        target = make_user("direct_holder", "viewer")
        peer = make_user("direct_peer", "viewer")
        UserPermission.objects.create(user=target, permission=Permission.objects.get(code="periodic_review.write"))
        self.assertIn("periodic_review.write", _allowed_codes(User.objects.get(pk=target.pk)))
        self.assertNotIn("periodic_review.write", _allowed_codes(User.objects.get(pk=peer.pk)))
        holders = {u.username for u in _users_with_permission("periodic_review.write")}
        self.assertIn("direct_holder", holders)
        self.assertNotIn("direct_peer", holders)

    def test_change_role_drops_direct_grants_and_records_them(self):
        row = _approved_flow(
            self.client,
            "req_admin",
            "appr_admin",
            "exec_admin",
            {
                "request_type": "change_role",
                "target_username": "target_user",
                "target_role": Role.objects.get(code="auditor").pk,
                "reference": "REF-ROLE-DIRECT",
            },
        )
        target = User.objects.get(username="target_user")
        UserPermission.objects.create(user=target, permission=Permission.objects.get(code="finding.approve"))
        response = self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(UserPermission.objects.filter(user=target).exists())
        event = AuditEvent.objects.get(event_code="access_request_executed", object_id=str(row.id))
        self.assertEqual(event.detail.get("revoked_direct_permissions"), ["finding.approve"])

    def test_grant_rejected_when_user_already_has_the_permission(self):
        row = _approved_flow(
            self.client,
            "req_admin",
            "appr_admin",
            "exec_admin",
            {
                "request_type": "grant_permission",
                "target_username": "target_user",
                "target_permission": Permission.objects.get(code="finding.approve").pk,
                "reference": "REF-GRANT-DUP",
            },
        )
        target = User.objects.get(username="target_user")
        UserPermission.objects.create(user=target, permission=Permission.objects.get(code="finding.approve"))
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertEqual(UserPermission.objects.filter(user=target).count(), 1)

    def test_grant_scope_is_explained_in_request_page(self):
        _approved_flow(
            self.client,
            "req_admin",
            "appr_admin",
            "exec_admin",
            {
                "request_type": "grant_permission",
                "target_username": "target_user",
                "target_permission": Permission.objects.get(code="finding.approve").pk,
                "reference": "REF-GRANT-SCOPE",
            },
        )
        response = self.client.get(reverse("accounts:admin_access_requests"))
        self.assertContains(response, "للمستخدم المستهدف وحده")

    def test_grant_permission_requires_permission_in_form(self):
        make_user("req_admin", "sysadmin")
        _login(self.client, "req_admin")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {"request_type": "grant_permission", "target_username": "target_user"},
        )
        self.assertFalse(AccessRequest.objects.filter(request_type="grant_permission").exists())


class ExecutionGuardsTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.role = Role.objects.get(code="auditor")
        self.target_user = make_user("target_user", "viewer")
        make_user("req_admin", "sysadmin")
        make_user("appr_admin", "sysadmin")
        make_user("exec_admin", "sysadmin")

    def _approved_row(self, client):
        _login(client, "req_admin")
        client.post(
            reverse("accounts:admin_access_requests"),
            {
                "request_type": "change_role",
                "target_username": "target_user",
                "target_role": self.role.pk,
                "reference": "REF-GUARD",
            },
        )
        row = AccessRequest.objects.latest("created_at")
        client.logout()
        _login(client, "appr_admin")
        client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        client.logout()
        return row

    def test_requester_cannot_execute_own_request(self):
        row = self._approved_row(self.client)
        _login(self.client, "req_admin")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertIsNone(row.executed_by)
        self.target_user.refresh_from_db()
        self.assertEqual(self.target_user.role.code, "viewer")

    def test_double_execution_blocked(self):
        row = self._approved_row(self.client)
        _login(self.client, "exec_admin")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        self.assertEqual(
            AuditEvent.objects.filter(event_code="access_request_executed", object_id=str(row.id)).count(),
            1,
        )

    def test_execute_without_approval_blocked(self):
        row = AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CHANGE_ROLE,
            target_username="target_user",
            requested_by=User.objects.get(username="req_admin"),
            status=AccessRequest.STATUS_PENDING,
        )
        _login(self.client, "exec_admin")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_PENDING)
        self.target_user.refresh_from_db()
        self.assertEqual(self.target_user.role.code, "viewer")

    def test_execute_missing_target_user_blocked(self):
        row = self._approved_row(self.client)
        self.target_user.is_active = False
        self.target_user.save(update_fields=["is_active"])
        _login(self.client, "exec_admin")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertIsNone(row.executed_by)


class CreateAccountFlowUnchangedTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_create_account_execution_still_marks_only(self):
        make_user("req_admin", "sysadmin")
        make_user("appr_admin", "sysadmin")
        make_user("exec_admin", "sysadmin")
        _login(self.client, "req_admin")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {
                "request_type": "create_account",
                "target_username": "new_hire",
                "target_role": Role.objects.get(code="auditor").pk,
                "target_email": "new_hire@alsaqi.iq",
                "reference": "REF-CA",
            },
        )
        row = AccessRequest.objects.latest("created_at")
        self.client.logout()
        _login(self.client, "appr_admin")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        self.client.logout()
        _login(self.client, "exec_admin")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        self.assertFalse(User.objects.filter(username="new_hire").exists())


class RevokePersonalPermissionTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def _grant(self, username="target_user", code="finding.approve"):
        user = User.objects.get(username=username)
        return UserPermission.objects.create(user=user, permission=Permission.objects.get(code=code))

    def _revoke_flow(self, reason="انتهت الحاجة بعد إغلاق المهمة"):
        make_user("req_admin", "sysadmin")
        make_user("appr_admin", "sysadmin")
        make_user("exec_admin", "sysadmin")
        make_user("target_user", "viewer")
        self._grant()
        _login(self.client, "req_admin")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {
                "request_type": "revoke_permission",
                "target_username": "target_user",
                "target_permission": Permission.objects.get(code="finding.approve").pk,
                "reference": "REF-REVOKE",
                "reason": reason,
            },
        )
        return AccessRequest.objects.filter(request_type="revoke_permission").order_by("-created_at").first()

    def test_revoke_follows_request_approval_and_execution_by_three_parties(self):
        row = self._revoke_flow()
        self.assertIsNotNone(row)
        # صاحب الطلب لا يعتمده، والمعتمِد لا ينفّذه (فصل المهام نفسه المطبّق على المنح)
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_PENDING)
        self.client.logout()
        _login(self.client, "appr_admin")
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertTrue(UserPermission.objects.filter(user__username="target_user").exists())
        self.client.logout()
        _login(self.client, "exec_admin")
        response = self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        self.assertFalse(UserPermission.objects.filter(user__username="target_user").exists())
        self.assertFalse(User.objects.get(username="target_user").has_permission("finding.approve"))
        event = AuditEvent.objects.get(event_code="access_request_executed", object_id=str(row.id))
        self.assertEqual(event.actor.username, "exec_admin")
        self.assertEqual(event.detail.get("request_type"), "revoke_permission")
        self.assertEqual(event.detail.get("permission"), "finding.approve")
        self.assertEqual(event.detail.get("reason"), "انتهت الحاجة بعد إغلاق المهمة")
        self.assertEqual(event.detail.get("scope"), "user")

    def test_revoke_requires_a_reason(self):
        row = self._revoke_flow(reason="  ")
        self.assertIsNone(row)

    def test_revoke_rejected_when_user_has_no_personal_grant(self):
        make_user("req_admin", "sysadmin")
        make_user("target_user", "viewer")
        _login(self.client, "req_admin")
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {
                "request_type": "revoke_permission",
                "target_username": "target_user",
                "target_permission": Permission.objects.get(code="finding.approve").pk,
                "reference": "REF-REVOKE-NONE",
                "reason": "اختبار",
            },
        )
        self.assertFalse(AccessRequest.objects.filter(request_type="revoke_permission").exists())

    def test_role_matrix_page_lists_personal_grants(self):
        make_user("roles_admin", "sysadmin")
        make_user("target_user", "viewer")
        self._grant()
        _login(self.client, "roles_admin")
        response = self.client.get(reverse("accounts:admin_roles"))
        self.assertContains(response, "الصلاحيات الشخصية")
        self.assertContains(response, "target_user")
        self.assertContains(response, "finding.approve")
