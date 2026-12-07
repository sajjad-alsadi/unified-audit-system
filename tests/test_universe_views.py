from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.universe.models import AuditableEntity
from apps.universe.models import RiskAssessment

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


ENTITY_POST_DATA = {
    "name_ar": "قسم تقنية المعلومات",
    "name_en": "IT Department",
    "entity_type": "department",
    "description": "أنظمة الدفع والبطاقات",
    "last_audit_date": "2026-03-15",
}


class UniverseViewPermissionTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def test_auditor_and_viewer_can_view_list_and_detail(self):
        make_user("plain_auditor", "auditor")
        _login(self.client, "plain_auditor")
        entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department")
        self.assertEqual(self.client.get(reverse("universe:entity_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("universe:entity_detail", args=[entity.pk])).status_code, 200)

    def test_auditor_cannot_create_edit_or_delete(self):
        make_user("plain_auditor", "auditor")
        _login(self.client, "plain_auditor")
        entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department")
        self.assertEqual(self.client.get(reverse("universe:entity_create")).status_code, 403)
        self.assertEqual(self.client.get(reverse("universe:entity_edit", args=[entity.pk])).status_code, 403)
        response = self.client.post(reverse("universe:entity_delete", args=[entity.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(AuditableEntity.objects.filter(pk=entity.pk, is_deleted=False).exists())

    def test_sysadmin_and_auditee_rejected_from_universe(self):
        make_user("app_admin", "sysadmin")
        _login(self.client, "app_admin")
        self.assertEqual(self.client.get(reverse("universe:entity_list")).status_code, 403)
        self.client.logout()
        make_user("client_user", "auditee")
        _login(self.client, "client_user")
        self.assertEqual(self.client.get(reverse("universe:entity_list")).status_code, 403)

    def test_viewer_cannot_create(self):
        make_user("read_only", "viewer")
        _login(self.client, "read_only")
        self.assertEqual(self.client.get(reverse("universe:entity_create")).status_code, 403)


class UniverseEntityCrudTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        make_user("dept_head", "head")
        _login(self.client, "dept_head")

    def test_create_generates_code_and_records_event(self):
        response = self.client.post(reverse("universe:entity_create"), ENTITY_POST_DATA)
        self.assertEqual(response.status_code, 302)
        entity = AuditableEntity.objects.get(name_ar="قسم تقنية المعلومات")
        self.assertEqual(entity.code, "ENT-1")
        self.assertEqual(entity.created_by.username, "dept_head")
        self.assertInAuditLog("entity_created", username="dept_head")

    def test_edit_records_changed_fields(self):
        entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department")
        response = self.client.post(
            reverse("universe:entity_edit", args=[entity.pk]),
            {**ENTITY_POST_DATA, "name_ar": "قسم تقنية المعلومات"},
        )
        self.assertEqual(response.status_code, 302)
        entity.refresh_from_db()
        self.assertEqual(entity.name_ar, "قسم تقنية المعلومات")
        self.assertInAuditLog("entity_updated", username="dept_head")

    def test_toggle_active_records_deactivation_and_reactivation(self):
        entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department")
        self.client.post(reverse("universe:entity_toggle_active", args=[entity.pk]))
        entity.refresh_from_db()
        self.assertFalse(entity.is_active)
        self.assertInAuditLog("entity_deactivated", username="dept_head")
        self.client.post(reverse("universe:entity_toggle_active", args=[entity.pk]))
        entity.refresh_from_db()
        self.assertTrue(entity.is_active)

    def test_delete_is_logical_and_recorded(self):
        entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department")
        response = self.client.post(reverse("universe:entity_delete", args=[entity.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AuditableEntity.objects.filter(pk=entity.pk, is_deleted=True).exists())
        self.assertInAuditLog("entity_deleted", username="dept_head")

    def test_delete_blocked_for_entity_with_assessment(self):
        entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department")
        RiskAssessment.objects.create(entity=entity, impact="high", likelihood="high")
        response = self.client.post(reverse("universe:entity_delete", args=[entity.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AuditableEntity.objects.filter(pk=entity.pk, is_deleted=False).exists())

    def test_create_rejects_hierarchy_cycle(self):
        parent = AuditableEntity.objects.create(name_ar="قسم أب", entity_type="department")
        response = self.client.post(
            reverse("universe:entity_create"),
            {**ENTITY_POST_DATA, "parent": str(parent.pk)},
        )
        self.assertEqual(response.status_code, 302)
        child = AuditableEntity.objects.get(name_ar="قسم تقنية المعلومات")
        self.client.post(
            reverse("universe:entity_edit", args=[parent.pk]),
            {"name_ar": "قسم أب", "entity_type": "department", "parent": str(child.pk)},
        )
        parent.refresh_from_db()
        self.assertIsNone(parent.parent_id)


class UniverseListTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        make_user("dept_head", "head")
        _login(self.client, "dept_head")

    def test_list_shows_tree_nesting(self):
        parent = AuditableEntity.objects.create(name_ar="شعبة التقنية", entity_type="department")
        AuditableEntity.objects.create(name_ar="نظام الدفع", entity_type="system_app", parent=parent)
        response = self.client.get(reverse("universe:entity_list"))
        self.assertContains(response, "شعبة التقنية")
        self.assertContains(response, "نظام الدفع")
        content = response.content.decode()
        self.assertLess(content.index("شعبة التقنية"), content.index("نظام الدفع"))

    def test_list_filter_by_type_and_search(self):
        AuditableEntity.objects.create(name_ar="شعبة التقنية", entity_type="department")
        AuditableEntity.objects.create(name_ar="فرع الرافدين", entity_type="branch")
        response = self.client.get(reverse("universe:entity_list"), {"type": "branch"})
        self.assertContains(response, "فرع الرافدين")
        self.assertNotContains(response, "شعبة التقنية")
        response = self.client.get(reverse("universe:entity_list"), {"q": "رافدين"})
        self.assertContains(response, "فرع الرافدين")
        self.assertNotContains(response, "شعبة التقنية")
        parent = AuditableEntity.objects.get(name_ar="شعبة التقنية")
        response = self.client.get(reverse("universe:entity_list"), {"q": parent.code})
        self.assertContains(response, "شعبة التقنية")

    def test_list_shows_next_due_date(self):
        from datetime import date

        entity = AuditableEntity.objects.create(
            name_ar="قسم أ",
            entity_type="department",
            last_audit_date=date(2026, 3, 15),
        )
        RiskAssessment.objects.create(entity=entity, impact="high", likelihood="medium")
        response = self.client.get(reverse("universe:entity_list"))
        self.assertContains(response, "2027/03/15")

    def test_deleted_entity_hidden_from_list(self):
        entity = AuditableEntity.objects.create(name_ar="قسم محذوف", entity_type="department")
        entity.delete()
        response = self.client.get(reverse("universe:entity_list"))
        self.assertNotContains(response, "قسم محذوف")

    def test_list_paginates_entities(self):
        for index in range(26):
            AuditableEntity.objects.create(name_ar=f"كيان ترقيم {index}", entity_type="department")
        response = self.client.get(reverse("universe:entity_list"))
        self.assertContains(response, 'class="uas-pager"')
        self.assertContains(response, "1 / 2")
        response = self.client.get(reverse("universe:entity_list"), {"page": "2"})
        self.assertContains(response, "2 / 2")
        self.assertNotContains(response, "كيان ترقيم 0")
