from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from apps.planning.models import AnnualPlan
from apps.planning.models import ChangeType
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.planning.models import PlanItemChange
from apps.universe.models import AuditableEntity
from tests.base import make_user

SEEDED_REFERENCE_CODES = {
    "cbi_instructions",
    "cbi_payment_regulations",
    "iso_27001",
    "iia_standards",
    "law_39_2015",
    "not_specified",
    "pci_dss_cpp",
}


class MandatoryReferenceSeedTests(TestCase):
    def test_seven_appendix2_references_seeded(self):
        codes = set(MandatoryReference.objects.values_list("code", flat=True))
        self.assertEqual(codes, SEEDED_REFERENCE_CODES)

    def test_not_specified_reference_active(self):
        reference = MandatoryReference.objects.get(code="not_specified")
        self.assertTrue(reference.is_active)
        self.assertEqual(reference.name_ar, "غير وارد")


class AnnualPlanModelTests(TestCase):
    def setUp(self):
        self.user = make_user("planner", role_code="supervisor")

    def _record_decision(self, plan):
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.user
        plan.external_decision_date = date(2026, 1, 15)
        plan.external_decision_ref = "قرار الإدارة العليا 25 لسنة 2026"
        plan.external_decision_recorded_by = self.user
        plan.external_decision_recorded_at = timezone.now()

    def _effective_plan(self, year=2026):
        plan = AnnualPlan.objects.create(year=year, title_ar="الخطة السنوية للتدقيق الداخلي", created_by=self.user)
        plan.status = "internally_approved"
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.user
        plan.save()
        self._record_decision(plan)
        plan.status = "effective"
        plan.save()
        return plan

    def test_unique_year_rejects_duplicate_plan(self):
        AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.user)
        with self.assertRaises(ValidationError):
            AnnualPlan(year=2026, title_ar="خطة مكررة", created_by=self.user).full_clean()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AnnualPlan.objects.create(year=2026, title_ar="خطة مكررة", created_by=self.user)

    def test_creation_only_as_draft(self):
        plan = AnnualPlan(
            year=2027,
            title_ar="خطة سنة 2027",
            status="effective",
            internal_approved_at=timezone.now(),
            internal_approved_by=self.user,
            external_decision_date=date(2027, 1, 10),
            external_decision_ref="قرار 1 لسنة 2027",
            external_decision_recorded_by=self.user,
            created_by=self.user,
        )
        with self.assertRaises(ValidationError):
            plan.save()

    def test_effective_requires_complete_internal_approval_and_external_decision(self):
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.user)
        plan.status = "effective"
        with self.assertRaises(ValidationError):
            plan.save()
        plan.refresh_from_db()
        self.assertEqual(plan.status, "draft")

    def test_decision_date_without_ref_rejected(self):
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.user)
        plan.external_decision_date = date(2026, 1, 15)
        with self.assertRaises(ValidationError):
            plan.full_clean()

    def test_decision_ref_without_date_rejected(self):
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.user)
        plan.external_decision_ref = "قرار بلا تاريخ"
        with self.assertRaises(ValidationError):
            plan.full_clean()

    def test_effective_reached_with_complete_data(self):
        plan = self._effective_plan()
        plan.refresh_from_db()
        self.assertEqual(plan.status, "effective")
        self.assertEqual(plan.external_decision_recorded_by, self.user)

    def test_backward_transition_from_effective_rejected(self):
        plan = self._effective_plan()
        plan.status = "internally_approved"
        with self.assertRaises(ValidationError):
            plan.save()
        plan.refresh_from_db()
        self.assertEqual(plan.status, "effective")

    def test_full_lifecycle_to_archived(self):
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.user)
        plan.status = "internally_approved"
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.user
        plan.save()
        self._record_decision(plan)
        plan.status = "effective"
        plan.save()
        plan.status = "archived"
        plan.save()
        plan.refresh_from_db()
        self.assertEqual(plan.status, "archived")

    def test_delete_is_logical(self):
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.user)
        plan.delete()
        refreshed = AnnualPlan.objects.get(pk=plan.pk)
        self.assertTrue(refreshed.is_deleted)


class PlanItemModelTests(TestCase):
    def setUp(self):
        self.user = make_user("planner", role_code="supervisor")
        self.plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.user)
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")

    def _item(self, sequence=1, **extra):
        defaults = dict(
            annual_plan=self.plan,
            sequence=sequence,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q1",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            created_by=self.user,
        )
        defaults.update(extra)
        return PlanItem(**defaults)

    def test_item_created_with_full_prd_fields(self):
        item = self._item(objective="تقييم فعالية الضوابط", planned_hours=120)
        item.save()
        item.refresh_from_db()
        self.assertEqual(item.quarter, "q1")
        self.assertEqual(item.audit_type, "technical")
        self.assertEqual(item.audit_method, "desk")
        self.assertEqual(item.planned_hours, 120)
        self.assertEqual(item.linked_entity, self.entity)

    def test_sequence_unique_within_plan(self):
        self._item(sequence=1).save()
        with self.assertRaises(ValidationError):
            self._item(sequence=1).save()

    def test_same_sequence_allowed_in_different_plans(self):
        other_plan = AnnualPlan.objects.create(year=2027, title_ar="الخطة 2027", created_by=self.user)
        self._item(sequence=1).save()
        PlanItem.objects.create(
            annual_plan=other_plan,
            sequence=1,
            activity_name="نشاط سنة لاحقة",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="compliance",
            audit_method="field_visit",
            mandatory_reference=self.reference,
        )
        self.assertEqual(other_plan.items.count(), 1)

    def test_invalid_quarter_rejected(self):
        item = self._item(quarter="q5")
        with self.assertRaises(ValidationError):
            item.full_clean()

    def test_missing_quarter_rejected(self):
        item = self._item(quarter="")
        with self.assertRaises(ValidationError):
            item.full_clean()

    def test_linked_entity_required(self):
        item = self._item(linked_entity=None)
        with self.assertRaises(ValidationError):
            item.full_clean()

    def test_delete_is_logical_and_record_kept_for_change_log(self):
        item = self._item()
        item.save()
        item.delete()
        refreshed = PlanItem.objects.get(pk=item.pk)
        self.assertTrue(refreshed.is_deleted)


class PlanItemChangeModelTests(TestCase):
    def setUp(self):
        self.user = make_user("planner", role_code="supervisor")
        self.plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة 2026", created_by=self.user)
        self.entity = AuditableEntity.objects.create(name_ar="قسم المالية", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="not_specified")
        self.item = PlanItem.objects.create(
            annual_plan=self.plan,
            sequence=1,
            activity_name="تدقيق المالية والتسويات",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="financial",
            audit_method="desk",
            mandatory_reference=self.reference,
            created_by=self.user,
        )

    def _change(self, **extra):
        defaults = dict(
            annual_plan=self.plan,
            plan_item=self.item,
            change_type=ChangeType.RESCHEDULE,
            reason="ظرف تشغيلي طارئ في الجهة الخاضعة",
            snapshot_before={"quarter": "q2"},
            snapshot_after={"quarter": "q3"},
            changed_by=self.user,
            changed_at=timezone.now(),
        )
        defaults.update(extra)
        return PlanItemChange(**defaults)

    def test_change_logged_with_snapshots(self):
        change = self._change()
        change.save()
        change.refresh_from_db()
        self.assertEqual(change.snapshot_before, {"quarter": "q2"})
        self.assertEqual(change.snapshot_after, {"quarter": "q3"})
        self.assertEqual(change.plan_item, self.item)

    def test_reason_required(self):
        change = self._change(reason="   ")
        with self.assertRaises(ValidationError):
            change.full_clean()

    def test_priority_reorder_requires_discussion_ref(self):
        change = self._change(change_type=ChangeType.PRIORITY_REORDER)
        with self.assertRaises(ValidationError):
            change.full_clean()
        change.discussion_ref = "محضر اجتماع الإدارة العليا 2026/03"
        change.full_clean()
        change.save()

    def test_other_change_types_do_not_require_discussion_ref(self):
        change = self._change(change_type=ChangeType.ADDITION)
        change.full_clean()
        change.save()

    def test_update_rejected_append_only(self):
        change = self._change()
        change.save()
        change.reason = "سبب مغاير بعد الحفظ"
        with self.assertRaises(ValidationError):
            change.save()

    def test_delete_rejected_append_only(self):
        change = self._change()
        change.save()
        with self.assertRaises(ValidationError):
            change.delete()
        self.assertTrue(PlanItemChange.objects.filter(pk=change.pk).exists())

    def test_queryset_update_rejected_append_only(self):
        change = self._change()
        change.save()
        with self.assertRaises(ValidationError):
            PlanItemChange.objects.filter(pk=change.pk).update(reason="سبب مغاير")

    def test_queryset_delete_rejected_append_only(self):
        change = self._change()
        change.save()
        with self.assertRaises(ValidationError):
            PlanItemChange.objects.filter(pk=change.pk).delete()
        self.assertTrue(PlanItemChange.objects.filter(pk=change.pk).exists())
