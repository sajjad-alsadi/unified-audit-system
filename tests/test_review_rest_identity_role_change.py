"""تغيير الدور يطبّع الشعبة والكيان ويتحقق من النموذج، وعميل التدقيق لا يُنشأ بلا كيان (ن-05، PRD A15)."""
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.forms import AccessRequestForm
from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import AccessRequest
from apps.accounts.models import Role
from apps.accounts.models import User
from apps.universe.models import AuditableEntity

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


class RoleChangeNormalizationTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.requester = make_user("rc_requester", "sysadmin")
        self.approver = make_user("rc_approver", "sysadmin")
        make_user("rc_executor", "sysadmin")
        self.entity = AuditableEntity.objects.create(name_ar="كيان", entity_type="department")

    def _execute_change(self, username, role_code):
        row = AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CHANGE_ROLE,
            target_username=username,
            target_role=Role.objects.get(code=role_code),
            requested_by=self.requester,
            approved_by=self.approver,
            approved_at=timezone.now(),
            status=AccessRequest.STATUS_APPROVED,
        )
        _login(self.client, "rc_executor")
        self.client.post(reverse("accounts:admin_access_request_execute", args=[row.id]))
        row.refresh_from_db()
        return row

    def test_auditee_moving_to_staff_role_loses_entity(self):
        target = make_user("rc_auditee", "auditee", entity=self.entity)
        row = self._execute_change("rc_auditee", "auditor")
        self.assertEqual(row.status, AccessRequest.STATUS_EXECUTED)
        target.refresh_from_db()
        self.assertEqual(target.role.code, "auditor")
        self.assertIsNone(target.entity_id)

    def test_staff_moving_to_auditee_loses_division(self):
        target = make_user("rc_staff", "auditor", division="control")
        User.objects.filter(pk=target.pk).update(entity=self.entity)
        self._execute_change("rc_staff", "auditee")
        target.refresh_from_db()
        self.assertEqual(target.role.code, "auditee")
        self.assertEqual(target.division, "")


class AuditeeRequiresEntityTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_model_rejects_auditee_without_entity(self):
        user = User(username="noent", email="noent@alsaqi.iq", full_name="x", role=Role.objects.get(code="auditee"))
        user.set_unusable_password()
        with self.assertRaises(ValidationError):
            user.full_clean()

    def test_create_account_request_for_auditee_requires_entity(self):
        form = AccessRequestForm(
            data={
                "request_type": AccessRequest.TYPE_CREATE_ACCOUNT,
                "target_username": "new_auditee",
                "target_role": Role.objects.get(code="auditee").pk,
                "target_email": "new_auditee@alsaqi.iq",
                "reference": "REF",
            }
        )
        self.assertFalse(form.is_valid())
