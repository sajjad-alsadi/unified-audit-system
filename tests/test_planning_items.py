from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.planning.models import PlanItemChange
from apps.universe.models import AuditableEntity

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


class PlanItemViewTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.supervisor = make_user("planner", "supervisor")
        self.head = make_user("chief", "head")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        self.plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.supervisor)

    def _item_post_data(self, sequence="1"):
        return {
            "sequence": sequence,
            "activity_name": "تدقيق حوكمة تقنية المعلومات وأمن المعلومات",
            "quarter": "q1",
            "linked_entity": str(self.entity.id),
            "concerned_departments": "تقنية المعلومات وأمن المعلومات",
            "core_processes": "إدارة الوصول والصلاحيات، إدارة التغيير",
            "deliverables": "تقرير حوكمة تقنية المعلومات، سجل المخاطر التقنية",
            "audit_type": "technical",
            "audit_method": "desk",
            "mandatory_reference": str(self.reference.id),
            "planned_hours": "120",
            "objective": "تقييم فعالية الضوابط",
        }

    def _login_supervisor(self):
        _login(self.client, "planner")

    def test_supervisor_creates_item_and_event_logged(self):
        self._login_supervisor()
        response = self.client.post(reverse("planning:item_create", args=[self.plan.pk]), self._item_post_data())
        self.assertEqual(response.status_code, 302)
        item = PlanItem.objects.get(annual_plan=self.plan, sequence=1)
        self.assertEqual(item.quarter, "q1")
        self.assertEqual(item.planned_hours, 120)
        self.assertEqual(item.created_by, self.supervisor)
        event = self.assertInAuditLog("plan_item_created", username="planner")
        self.assertEqual(event.object_id, str(item.id))
        self.assertIsNotNone(event.ip_address)

    def test_duplicate_sequence_rejected(self):
        PlanItem.objects.create(
            annual_plan=self.plan,
            sequence=1,
            activity_name="نشاط قائم",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="compliance",
            audit_method="field_visit",
            mandatory_reference=self.reference,
            created_by=self.supervisor,
        )
        self._login_supervisor()
        response = self.client.post(reverse("planning:item_create", args=[self.plan.pk]), self._item_post_data())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(PlanItem.objects.filter(annual_plan=self.plan).count(), 1)

    def test_invalid_quarter_rejected(self):
        self._login_supervisor()
        data = self._item_post_data()
        data["quarter"] = "q5"
        response = self.client.post(reverse("planning:item_create", args=[self.plan.pk]), data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("quarter", response.context["form"].errors)
        self.assertEqual(PlanItem.objects.filter(annual_plan=self.plan).count(), 0)

    def test_item_edit_in_draft_updates_and_logs_changed_fields(self):
        item = PlanItem.objects.create(
            annual_plan=self.plan,
            sequence=1,
            activity_name="نشاط أولي",
            quarter="q1",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            created_by=self.supervisor,
        )
        self._login_supervisor()
        data = self._item_post_data()
        data["activity_name"] = "تدقيق أنظمة الدفع والبطاقات"
        data["quarter"] = "q3"
        response = self.client.post(reverse("planning:item_edit", args=[self.plan.pk, item.pk]), data)
        self.assertEqual(response.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.activity_name, "تدقيق أنظمة الدفع والبطاقات")
        self.assertEqual(item.quarter, "q3")
        event = self.assertInAuditLog("plan_item_updated", username="planner")
        self.assertIn("activity_name", event.detail.get("changed_fields", []))
        self.assertIn("quarter", event.detail.get("changed_fields", []))

    def test_item_delete_is_logical_and_logged(self):
        item = PlanItem.objects.create(
            annual_plan=self.plan,
            sequence=1,
            activity_name="نشاط للحذف",
            quarter="q4",
            linked_entity=self.entity,
            audit_type="financial",
            audit_method="field_visit",
            mandatory_reference=self.reference,
            created_by=self.supervisor,
        )
        self._login_supervisor()
        response = self.client.post(reverse("planning:item_delete", args=[self.plan.pk, item.pk]))
        self.assertEqual(response.status_code, 302)
        item.refresh_from_db()
        self.assertTrue(item.is_deleted)
        self.assertInAuditLog("plan_item_deleted", username="planner")

    def test_item_edit_rejected_after_internal_approval(self):
        item = PlanItem.objects.create(
            annual_plan=self.plan,
            sequence=1,
            activity_name="نشاط معتمد",
            quarter="q1",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            created_by=self.supervisor,
        )
        self.plan.status = "internally_approved"
        self.plan.internal_approved_at = timezone.now()
        self.plan.internal_approved_by = self.head
        self.plan.save()
        self._login_supervisor()
        data = self._item_post_data()
        data["activity_name"] = "تعديل خارج سجل التعديلات"
        response = self.client.post(reverse("planning:item_edit", args=[self.plan.pk, item.pk]), data)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["change_form"].errors)
        item.refresh_from_db()
        self.assertEqual(item.activity_name, "نشاط معتمد")
        self.assertFalse(PlanItemChange.objects.exists())
        self.assertFalse(AuditEvent.objects.filter(event_code="plan_item_updated").exists())

    def test_viewer_cannot_create_or_edit_items(self):
        make_user("read_only", "viewer")
        _login(self.client, "read_only")
        self.assertEqual(self.client.get(reverse("planning:item_create", args=[self.plan.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("planning:plan_detail", args=[self.plan.pk])).status_code, 200)
