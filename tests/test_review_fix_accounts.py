"""ع-12: طلب إنشاء الحساب يقيّد الدور والبريد والشعبة والكيان، والمنفّذ لا يختار كلمة المرور.

PRD A13 (تسليم بيانات الدخول بقناتين وتغيير كلمة المرور الأولية)، A15 (لا حساب إلا بطلب موافق عليه،
CBI 8.1.4)، و9.3 (فصل المهام: صاحب الطلب ≠ المعتمد ≠ المنفّذ).
"""

import json
import re
from unittest.mock import patch

from django.core import mail
from django.urls import reverse

from apps.accounts.forms import AccessRequestForm, UserCreateForm
from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import AccessRequest, PasswordResetToken, Role, User
from apps.auditlog.models import AuditEvent
from apps.universe.models import AuditableEntity

from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now

NEW_PASSWORD = "N3w!Activation#2026"


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


def _record_fails_for(target_event):
    from apps.auditlog.service import record as real_record

    def side_effect(event_code, *args, **kwargs):
        if event_code == target_event:
            raise RuntimeError("audit service unavailable")
        return real_record(event_code, *args, **kwargs)

    return side_effect


class CreateAccountFlowMixin:
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.requester = make_user("ca_requester", "sysadmin")
        self.approver = make_user("ca_approver", "sysadmin")
        self.executor = make_user("ca_executor", "sysadmin")

    def _file_request(self, username, role_code="auditor", email=None, division="", entity=None):
        _login(self.client, self.requester.username)
        payload = {
            "request_type": AccessRequest.TYPE_CREATE_ACCOUNT,
            "target_username": username,
            "target_role": Role.objects.get(code=role_code).pk,
            "target_email": email or f"{username}@alsaqi.iq",
            "target_division": division,
            "reference": "REF-CA",
        }
        if entity is not None:
            payload["target_entity"] = entity.pk
        self.client.post(reverse("accounts:admin_access_requests"), payload)
        return AccessRequest.objects.get(target_username=username, request_type=AccessRequest.TYPE_CREATE_ACCOUNT)

    def _approve_and_execute(self, row):
        _login(self.client, self.approver.username)
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        _login(self.client, self.executor.username)
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        return row

    def _create(self, username, **overrides):
        payload = {"username": username, "full_name": "موظف جديد"}
        payload.update(overrides)
        return self.client.post(reverse("accounts:admin_user_create"), payload)


class CreateAccountRequestBindsSpecTests(CreateAccountFlowMixin, BaseUserTestCase):
    def test_request_without_role_or_email_is_rejected(self):
        _login(self.client, self.requester.username)
        self.client.post(
            reverse("accounts:admin_access_requests"),
            {"request_type": "create_account", "target_username": "unbound_user", "reference": "REF-X"},
        )
        self.assertFalse(AccessRequest.objects.filter(target_username="unbound_user").exists())

    def test_request_form_validates_account_spec(self):
        auditor = Role.objects.get(code="auditor")
        auditee = Role.objects.get(code="auditee")
        entity = AuditableEntity.objects.create(name_ar="قسم", entity_type="department")
        base = {"request_type": "create_account", "target_username": "spec_user", "reference": "R"}
        cases = [
            {"target_role": auditor.pk},  # بلا بريد
            {"target_email": "spec_user@alsaqi.iq"},  # بلا دور
            {"target_role": auditor.pk, "target_email": "spec_user@example.com"},  # نطاق خاطئ
            {"target_role": auditor.pk, "target_email": "ca_executor@alsaqi.iq"},  # بريد مستخدم
            {"target_role": auditee.pk, "target_email": "spec_user@alsaqi.iq", "target_division": "control"},
            {"target_role": auditor.pk, "target_email": "spec_user@alsaqi.iq", "target_entity": entity.pk},
        ]
        for extra in cases:
            with self.subTest(extra=extra):
                self.assertFalse(AccessRequestForm(data={**base, **extra}).is_valid())
        ok = AccessRequestForm(data={**base, "target_role": auditee.pk, "target_email": "Spec_User@alsaqi.iq", "target_entity": entity.pk})
        self.assertTrue(ok.is_valid(), ok.errors)
        self.assertEqual(ok.cleaned_data["target_email"], "spec_user@alsaqi.iq")

    def test_create_form_has_no_role_email_or_password_fields(self):
        fields = set(UserCreateForm().fields)
        self.assertEqual(fields, {"username", "full_name"})

    def test_approver_sees_requested_email_in_list(self):
        self._file_request("listed_user", email="listed_user@alsaqi.iq")
        _login(self.client, self.approver.username)
        response = self.client.get(reverse("accounts:admin_access_requests"))
        self.assertContains(response, "listed_user@alsaqi.iq")


class CreateAccountUsesApprovedSpecTests(CreateAccountFlowMixin, BaseUserTestCase):
    def test_account_created_with_request_role_and_spec(self):
        row = self._approve_and_execute(self._file_request("bound_user", role_code="auditor", division="control"))
        response = self._create("bound_user")
        self.assertRedirects(response, reverse("accounts:admin_users"))
        user = User.objects.get(username="bound_user")
        self.assertEqual(user.role, row.target_role)
        self.assertEqual(user.role.code, "auditor")
        self.assertEqual(user.email, "bound_user@alsaqi.iq")
        self.assertEqual(user.division, "control")

    def test_role_override_attempt_is_ignored(self):
        self._approve_and_execute(self._file_request("override_user", role_code="viewer"))
        entity = AuditableEntity.objects.create(name_ar="قسم", entity_type="department")
        self._create(
            "override_user",
            role=Role.objects.get(code="sysadmin").pk,
            target_role=Role.objects.get(code="head").pk,
            email="attacker_box@alsaqi.iq",
            division="financial_audit",
            entity=entity.pk,
        )
        user = User.objects.get(username="override_user")
        self.assertEqual(user.role.code, "viewer")
        self.assertEqual(user.email, "override_user@alsaqi.iq")
        self.assertEqual(user.division, "")
        self.assertIsNone(user.entity_id)
        self.assertFalse(user.has_permission("users.manage"))

    def test_auditee_account_gets_request_entity(self):
        entity = AuditableEntity.objects.create(name_ar="شعبة", entity_type="department")
        self._approve_and_execute(self._file_request("client_user", role_code="auditee", entity=entity))
        self._create("client_user")
        user = User.objects.get(username="client_user")
        self.assertEqual(user.role.code, "auditee")
        self.assertEqual(user.entity, entity)

    def test_legacy_request_without_spec_cannot_create_account(self):
        AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
            target_username="legacy_user",
            requested_by=self.requester,
            approved_by=self.approver,
            executed_by=self.executor,
            status=AccessRequest.STATUS_EXECUTED,
        )
        _login(self.client, self.executor.username)
        response = self._create("legacy_user", role=Role.objects.get(code="auditor").pk, email="legacy_user@alsaqi.iq")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="legacy_user").exists())
        self.assertFalse(AuditEvent.objects.filter(event_code="user_created").exists())


class ExecutorCannotKnowPasswordTests(CreateAccountFlowMixin, BaseUserTestCase):
    def test_executor_cannot_supply_password(self):
        self._approve_and_execute(self._file_request("nopass_user"))
        self._create("nopass_user", temporary_password=TEST_PASSWORD)
        user = User.objects.get(username="nopass_user")
        self.assertFalse(user.has_usable_password())
        self.assertFalse(user.check_password(TEST_PASSWORD))
        self.assertTrue(user.must_change_password)

        self.client.logout()
        self.client.post(reverse("accounts:login"), {"username": "nopass_user", "password": TEST_PASSWORD})
        self.assertNotIn("pending_user_id", self.client.session)

    def test_activation_link_goes_to_approved_email_only_and_sets_password(self):
        self._approve_and_execute(self._file_request("link_user", email="link_user@alsaqi.iq"))
        with self.captureOnCommitCallbacks(execute=True):
            self._create("link_user")
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["link_user@alsaqi.iq"])
        # قناتان مختلفتان: الرسالة لا تحمل اسم المستخدم (PRD A13).
        self.assertNotIn("link_user", message.body.replace("link_user@alsaqi.iq", ""))
        match = re.search(r"/password/reset/([^/\s]+)/", message.body)
        self.assertIsNotNone(match)
        token = match.group(1)

        user = User.objects.get(username="link_user")
        self.assertEqual(PasswordResetToken.objects.filter(user=user, used_at__isnull=True).count(), 1)

        self.client.logout()
        response = self.client.post(
            reverse("accounts:password_reset", args=[token]),
            {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD},
        )
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        user.refresh_from_db()
        self.assertTrue(user.check_password(NEW_PASSWORD))
        self.assertFalse(user.must_change_password)

        reused = self.client.post(
            reverse("accounts:password_reset", args=[token]),
            {"new_password1": "An0ther!Password#99", "new_password2": "An0ther!Password#99"},
        )
        self.assertEqual(reused.status_code, 400)

    def test_first_login_with_initial_credential_forces_change(self):
        self._approve_and_execute(self._file_request("first_user"))
        self._create("first_user")
        user = User.objects.get(username="first_user")
        self.assertTrue(user.must_change_password)
        # أي بيانات أولية تصل المستخدم لا تُلغي إلزام التغيير عند أول دخول.
        user.set_password(TEST_PASSWORD)
        user.save(update_fields=["password", "password_changed_at"])
        _login(self.client, "first_user")
        response = self.client.get(reverse("core:dashboard"))
        self.assertRedirects(response, reverse("accounts:force_change_password"), fetch_redirect_response=False)


class CreateAccountSegregationTests(CreateAccountFlowMixin, BaseUserTestCase):
    def test_same_person_cannot_request_approve_and_execute(self):
        row = self._file_request("sod_user")
        _login(self.client, self.requester.username)
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_PENDING)

        _login(self.client, self.approver.username)
        self.client.post(reverse("accounts:admin_access_request_decide", args=[row.id]), {"decision": "approve"})
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)

        _login(self.client, self.requester.username)
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        self.assertEqual(row.status, AccessRequest.STATUS_APPROVED)
        self.assertIsNone(row.executed_by)

    def test_creation_rechecks_segregation_on_locked_request(self):
        auditor = Role.objects.get(code="auditor")
        cases = {
            "self_exec_req": dict(requested_by=self.executor, approved_by=self.approver),
            "self_exec_app": dict(requested_by=self.requester, approved_by=self.executor),
            "self_req_app": dict(requested_by=self.approver, approved_by=self.approver),
        }
        for username, people in cases.items():
            AccessRequest.objects.create(
                request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
                target_username=username,
                target_role=auditor,
                target_email=f"{username}@alsaqi.iq",
                executed_by=self.executor,
                status=AccessRequest.STATUS_EXECUTED,
                **people,
            )
        _login(self.client, self.executor.username)
        for username in cases:
            with self.subTest(username=username):
                response = self._create(username)
                self.assertEqual(response.status_code, 200)
                self.assertFalse(User.objects.filter(username=username).exists())

    def test_other_admin_cannot_complete_someone_elses_execution(self):
        self._approve_and_execute(self._file_request("foreign_user"))
        make_user("ca_intruder", "sysadmin")
        _login(self.client, "ca_intruder")
        response = self._create("foreign_user")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="foreign_user").exists())


class CreateAccountAuditTests(CreateAccountFlowMixin, BaseUserTestCase):
    def test_audit_detail_has_request_spec_and_no_secret(self):
        row = self._approve_and_execute(self._file_request("audit_user", role_code="supervisor"))
        with self.captureOnCommitCallbacks(execute=True):
            self._create("audit_user", temporary_password=TEST_PASSWORD, password=TEST_PASSWORD)
        token = re.search(r"/password/reset/([^/\s]+)/", mail.outbox[0].body).group(1)
        event = AuditEvent.objects.get(event_code="user_created")
        self.assertEqual(event.username_snapshot, self.executor.username)
        self.assertEqual(event.detail["role"], "supervisor")
        self.assertEqual(event.detail["access_request"], str(row.id))
        dumped = json.dumps(list(AuditEvent.objects.values_list("detail", flat=True)), ensure_ascii=False, default=str)
        self.assertNotIn(TEST_PASSWORD, dumped)
        self.assertNotIn(token, dumped)
        for key in event.detail:
            self.assertNotIn("password", key)
            self.assertNotIn("token", key)

    def test_creation_rolls_back_when_audit_fails(self):
        self._approve_and_execute(self._file_request("rollback_user"))
        with self.captureOnCommitCallbacks(execute=True):
            with patch("apps.accounts.views.record", side_effect=_record_fails_for("user_created")):
                with self.assertRaises(RuntimeError):
                    self._create("rollback_user")
        self.assertFalse(User.objects.filter(username="rollback_user").exists())
        self.assertFalse(PasswordResetToken.objects.filter(user__username="rollback_user").exists())
        self.assertEqual(len(mail.outbox), 0)
