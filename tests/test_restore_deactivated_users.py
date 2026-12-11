from io import StringIO
import uuid

from django.core.management import call_command

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent

from tests.base import BaseUserTestCase
from tests.base import make_user


def deactivate_via_buggy_view(user):
    """يحاكي أثر زر التعطيل القديم المعيب: تعطيل + حذف منطقي معاً مع حدث التدقيق."""
    user.is_active = False
    user.is_deleted = True
    user.save(update_fields=["is_active", "is_deleted"])
    AuditEvent.objects.create(
        id=uuid.uuid4(),
        event_code="user_deactivated",
        username_snapshot="app_admin",
        object_type="User",
        object_id=str(user.id),
    )


class RestoreDeactivatedUsersTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def _affected_user(self, username):
        target = make_user(username, "auditor")
        deactivate_via_buggy_view(target)
        return User.objects.get(username=username)

    def _run(self, *args):
        out = StringIO()
        call_command("restore_deactivated_users", *args, stdout=out)
        return out.getvalue()

    def test_dry_run_lists_affected_users_without_change(self):
        target = self._affected_user("legacy_user")
        output = self._run()
        self.assertIn("legacy_user", output)
        target.refresh_from_db()
        self.assertTrue(target.is_deleted)
        self.assertFalse(target.is_active)

    def test_apply_restores_affected_user_and_records_audit(self):
        target = self._affected_user("legacy_restore")
        self._run("--apply")
        target.refresh_from_db()
        self.assertFalse(target.is_deleted)
        self.assertTrue(target.is_active)
        self.assertInAuditLog("user_restored", username="system")

    def test_apply_skips_logically_deleted_user_without_deactivation_event(self):
        target = make_user("really_deleted", "auditor")
        target.is_active = False
        target.is_deleted = True
        target.save(update_fields=["is_active", "is_deleted"])
        self._run("--apply")
        target.refresh_from_db()
        self.assertTrue(target.is_deleted, "الحذف المنطقي الحقيقي يجب ألا يمسه الاستعادة")
        self.assertFalse(target.is_active)

    def test_apply_skips_deleted_user_still_active(self):
        target = make_user("deleted_active", "auditor")
        target.is_deleted = True
        target.save(update_fields=["is_deleted"])
        self._run("--apply")
        target.refresh_from_db()
        self.assertTrue(target.is_deleted)
        self.assertTrue(target.is_active)

    def test_apply_skips_user_deactivated_after_fix(self):
        target = make_user("fresh_deactivated", "auditor")
        target.is_active = False
        target.save(update_fields=["is_active"])
        self._run("--apply")
        target.refresh_from_db()
        self.assertFalse(target.is_deleted)
        self.assertFalse(target.is_active)

    def test_apply_skips_activated_user_without_double_restore(self):
        target = self._affected_user("twice_user")
        self._run("--apply")
        self._run("--apply")
        target.refresh_from_db()
        self.assertTrue(target.is_active)
        self.assertEqual(AuditEvent.objects.filter(event_code="user_restored", object_id=str(target.id)).count(), 1)
