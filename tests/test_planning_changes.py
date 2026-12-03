from django.core.exceptions import ValidationError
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


def _item_post_data(entity, reference, sequence="1"):
    return {
        "sequence": sequence,
        "activity_name": "تدقيق حوكمة تقنية المعلومات",
        "quarter": "q1",
        "linked_entity": str(entity.id),
        "concerned_departments": "تقنية المعلومات",
        "core_processes": "إدارة الوصول والصلاحيات",
        "deliverables": "تقرير الحوكمة",
        "audit_type": "technical",
        "audit_method": "desk",
        "mandatory_reference": str(reference.id),
        "planned_hours": "100",
        "objective": "تقييم فعالية الضوابط",
    }


class PlanItemChangeFlowTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.supervisor = make_user("planner", "supervisor")
        self.head = make_user("chief", "head")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        self.plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.supervisor)
        self.item = PlanItem.objects.create(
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

    def _login_supervisor(self):
        _login(self.client, "planner")

    def _edit_post(self, item, **overrides):
        data = _item_post_data(self.entity, self.reference, sequence=str(item.sequence))
        data.update(overrides)
        return data

    def test_edit_without_reason_rejected(self):
        self._login_supervisor()
        data = self._edit_post(self.item)
        data["activity_name"] = "تعديل بلا سبب"
        response = self.client.post(reverse("planning:item_edit", args=[self.plan.pk, self.item.pk]), data)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["change_form"].errors)
        self.item.refresh_from_db()
        self.assertEqual(self.item.activity_name, "نشاط معتمد")
        self.assertEqual(PlanItemChange.objects.count(), 0)
        self.assertFalse(AuditEvent.objects.filter(event_code="plan_change_logged").exists())

    def test_content_edit_with_reason_creates_appended_change(self):
        self._login_supervisor()
        data = self._edit_post(self.item)
        data["activity_name"] = "نشاط معدَّل بالمحتوى"
        data["change-change_reason"] = "تحديث نطاق النشاط بحسب الملحق التشغيلي"
        response = self.client.post(reverse("planning:item_edit", args=[self.plan.pk, self.item.pk]), data)
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.activity_name, "نشاط معدَّل بالمحتوى")
        change = PlanItemChange.objects.get()
        self.assertEqual(change.change_type, "content_edit")
        self.assertEqual(change.reason, "تحديث نطاق النشاط بحسب الملحق التشغيلي")
        self.assertEqual(change.changed_by, self.supervisor)
        self.assertEqual(change.snapshot_before.get("activity_name"), "نشاط معتمد")
        self.assertEqual(change.snapshot_after.get("activity_name"), "نشاط معدَّل بالمحتوى")
        event = self.assertInAuditLog("plan_change_logged", username="planner")
        self.assertEqual(event.detail.get("change_type"), "content_edit")

    def test_reorder_without_discussion_ref_rejected(self):
        self._login_supervisor()
        data = self._edit_post(self.item, sequence="3")
        data["change-change_reason"] = "إعادة ترتيب"
        response = self.client.post(reverse("planning:item_edit", args=[self.plan.pk, self.item.pk]), data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("discussion_ref", response.context["change_form"].errors)
        self.item.refresh_from_db()
        self.assertEqual(self.item.sequence, 1)
        self.assertEqual(PlanItemChange.objects.count(), 0)

    def test_reorder_with_discussion_ref_accepted(self):
        self._login_supervisor()
        data = self._edit_post(self.item, sequence="3")
        data["change-change_reason"] = "إعادة ترتيب أولويات الربع الأول"
        data["change-discussion_ref"] = "محضر اجتماع الإدارة العليا 2026-02-10"
        response = self.client.post(reverse("planning:item_edit", args=[self.plan.pk, self.item.pk]), data)
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.sequence, 3)
        change = PlanItemChange.objects.get()
        self.assertEqual(change.change_type, "priority_reorder")
        self.assertEqual(change.discussion_ref, "محضر اجتماع الإدارة العليا 2026-02-10")
        event = self.assertInAuditLog("plan_change_logged", username="planner")
        self.assertEqual(event.detail.get("discussion_ref"), "محضر اجتماع الإدارة العليا 2026-02-10")

    def test_quarter_change_logged_as_reschedule(self):
        self._login_supervisor()
        data = self._edit_post(self.item)
        data["quarter"] = "q2"
        data["change-change_reason"] = "إعادة جدولة النشاط للربع الثاني"
        response = self.client.post(reverse("planning:item_edit", args=[self.plan.pk, self.item.pk]), data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PlanItemChange.objects.get().change_type, "reschedule")

    def test_addition_and_deletion_logged_in_approved_plan(self):
        self._login_supervisor()
        data = _item_post_data(self.entity, self.reference, sequence="2")
        data["change-change_reason"] = "إضافة نشاط بتكليف لاحق"
        response = self.client.post(reverse("planning:item_create", args=[self.plan.pk]), data)
        self.assertEqual(response.status_code, 302)
        added = PlanItem.objects.get(annual_plan=self.plan, sequence=2)
        self.assertEqual(PlanItemChange.objects.filter(change_type="addition").count(), 1)

        delete_data = {"change-change_reason": "إلغاء النشاط بعد مراجعة النطاق"}
        response = self.client.post(reverse("planning:item_delete", args=[self.plan.pk, added.pk]), delete_data)
        self.assertEqual(response.status_code, 302)
        added.refresh_from_db()
        self.assertTrue(added.is_deleted)
        deletion = PlanItemChange.objects.get(change_type="deletion")
        self.assertEqual(deletion.plan_item, added)
        self.assertTrue(deletion.snapshot_after.get("is_deleted"))
        self.assertInAuditLog("plan_item_deleted", username="planner")

    def test_archived_plan_rejects_item_edit_entirely(self):
        self.plan.status = "archived"
        self.plan.save()
        self._login_supervisor()
        data = self._edit_post(self.item)
        data["change-change_reason"] = "محاولة تعديل خطة مؤرشفة"
        response = self.client.post(reverse("planning:item_edit", args=[self.plan.pk, self.item.pk]), data)
        self.assertEqual(response.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.activity_name, "نشاط معتمد")
        self.assertEqual(PlanItemChange.objects.count(), 0)

    def test_draft_edits_do_not_create_changes(self):
        draft = AnnualPlan.objects.create(year=2027, title_ar="الخطة 2027", created_by=self.supervisor)
        draft_item = PlanItem.objects.create(
            annual_plan=draft,
            sequence=1,
            activity_name="نشاط مسودة",
            quarter="q1",
            linked_entity=self.entity,
            audit_type="operational",
            audit_method="desk",
            mandatory_reference=self.reference,
            created_by=self.supervisor,
        )
        self._login_supervisor()
        data = _item_post_data(self.entity, self.reference)
        data["activity_name"] = "نشاط مسودة معدَّل"
        response = self.client.post(reverse("planning:item_edit", args=[draft.pk, draft_item.pk]), data)
        self.assertEqual(response.status_code, 302)
        draft_item.refresh_from_db()
        self.assertEqual(draft_item.activity_name, "نشاط مسودة معدَّل")
        self.assertEqual(PlanItemChange.objects.count(), 0)
        self.assertFalse(AuditEvent.objects.filter(event_code="plan_change_logged").exists())

    def test_change_record_is_append_only(self):
        change = PlanItemChange.objects.create(
            annual_plan=self.plan,
            plan_item=self.item,
            change_type="content_edit",
            reason="سبب أصلي موثق",
            snapshot_before={},
            snapshot_after={},
            changed_by=self.supervisor,
        )
        change.reason = "عبث لاحق"
        with self.assertRaises(ValidationError):
            change.save()
        change.refresh_from_db()
        self.assertEqual(change.reason, "سبب أصلي موثق")
        with self.assertRaises(ValidationError):
            change.delete()

    def test_change_log_shown_in_plan_detail(self):
        PlanItemChange.objects.create(
            annual_plan=self.plan,
            plan_item=self.item,
            change_type="content_edit",
            reason="سبب مرئي في التفاصيل",
            snapshot_before={},
            snapshot_after={},
            changed_by=self.supervisor,
        )
        self._login_supervisor()
        response = self.client.get(reverse("planning:plan_detail", args=[self.plan.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "سجل تعديلات الملحق التشغيلي")
        self.assertContains(response, "سبب مرئي في التفاصيل")
