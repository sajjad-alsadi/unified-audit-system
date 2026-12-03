from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import EngagementStatus
from apps.engagements.models import IndependenceDeclaration
from apps.engagements.models import ProgramStatus
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.engagements.models import next_sequence
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity
from tests.base import make_user


class EngagementModelTests(TestCase):
    def setUp(self):
        self.head = make_user("chief", role_code="head")
        self.supervisor = make_user("super1", role_code="supervisor")
        self.auditor = make_user("auditor1", role_code="auditor")
        self.plan = self._effective_plan()
        self.item = self._plan_item()
        self.entity = self.item.linked_entity

    def _effective_plan(self, year=2026):
        plan = AnnualPlan.objects.create(year=year, title_ar="الخطة السنوية", created_by=self.head)
        plan.status = "internally_approved"
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.head
        plan.save()
        plan.external_decision_date = date(2026, 1, 15)
        plan.external_decision_ref = "قرار الإدارة العليا"
        plan.external_decision_recorded_by = self.head
        plan.external_decision_recorded_at = timezone.now()
        plan.status = "effective"
        plan.save()
        return plan

    def _plan_item(self, sequence=1):
        return PlanItem.objects.create(
            annual_plan=self.plan,
            sequence=sequence,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department"),
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=MandatoryReference.objects.get(code="iso_27001"),
            planned_hours=120,
            created_by=self.head,
            updated_by=self.head,
        )

    def _engagement(self, **extra):
        defaults = dict(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=self.item,
            division="financial_audit",
            title_ar="مهمة تدقيق حوكمة تقنية المعلومات",
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        defaults.update(extra)
        return Engagement.objects.create(**defaults)

    def test_engagement_number_format(self):
        engagement = self._engagement()
        self.assertEqual(engagement.engagement_number, "1-2-2026")

    def test_sequence_unique_per_year(self):
        self._engagement()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Engagement.objects.create(
                engagement_year=2026,
                sequence=1,
                quarter="q2",
                plan_item=self.item,
                division="control",
                title_ar="مهمة ثانية",
                linked_entity=self.entity,
                engagement_type="technical",
                audit_method="desk",
                lead_supervisor=self.supervisor,
            )

    def test_next_sequence_continuous_across_quarters(self):
        self._engagement()
        self.assertEqual(next_sequence(2026), 2)
        unscheduled = self._engagement(is_unscheduled=True, plan_item=None, commission_ref="تكليف الإدارة العليا رقم 7", quarter="q3")
        self.assertEqual(unscheduled.engagement_number, "2-3-2026")
        self.assertEqual(next_sequence(2026), 3)

    def test_scheduled_requires_plan_item(self):
        with self.assertRaises(ValidationError):
            engagement = Engagement(
                engagement_year=2026,
                sequence=next_sequence(2026),
                quarter="q2",
                plan_item=None,
                division="financial_audit",
                title_ar="مهمة بلا بند",
                linked_entity=self.entity,
                engagement_type="technical",
                audit_method="desk",
                lead_supervisor=self.supervisor,
            )
            engagement.full_clean()

    def test_unscheduled_requires_commission_ref(self):
        with self.assertRaises(ValidationError):
            engagement = Engagement(
                engagement_year=2026,
                sequence=next_sequence(2026),
                quarter="q3",
                is_unscheduled=True,
                commission_ref="",
                division="financial_audit",
                title_ar="مهمة تكليف",
                linked_entity=self.entity,
                engagement_type="technical",
                audit_method="desk",
                lead_supervisor=self.supervisor,
            )
            engagement.full_clean()

    def test_unscheduled_created_without_plan_item(self):
        engagement = self._engagement(is_unscheduled=True, plan_item=None, commission_ref="تكليف رقم 9", quarter="q3")
        self.assertEqual(engagement.status, EngagementStatus.PLANNED)

    def test_illegal_transition_rejected(self):
        engagement = self._engagement()
        engagement.status = EngagementStatus.COMPLETED
        with self.assertRaises(ValidationError):
            engagement.save()

    def test_cancel_requires_reason(self):
        engagement = self._engagement()
        engagement.status = EngagementStatus.CANCELLED
        engagement.cancelled_reason = ""
        with self.assertRaises(ValidationError):
            engagement.save()

    def test_cancel_from_head_path_with_reason(self):
        engagement = self._engagement()
        engagement.status = EngagementStatus.CANCELLED
        engagement.cancelled_reason = "تعذر توفير البيانات من الجهة"
        engagement.save()
        self.assertEqual(Engagement.objects.get(pk=engagement.pk).status, EngagementStatus.CANCELLED)

    def test_start_gate_requires_approved_program_and_all_declarations(self):
        engagement = self._engagement()
        member = EngagementMember.objects.create(engagement=engagement, user=self.auditor, assigned_by=self.head)
        program = WorkProgram.objects.create(engagement=engagement, created_by=self.head)

        engagement.status = EngagementStatus.IN_PROGRESS
        with self.assertRaises(ValidationError):
            engagement.save()

        program.status = ProgramStatus.APPROVED
        program.approved_by = self.head
        program.approved_at = timezone.now()
        program.save()

        engagement.status = EngagementStatus.IN_PROGRESS
        with self.assertRaises(ValidationError):
            engagement.save()

        IndependenceDeclaration.objects.create(
            engagement=engagement,
            member=member,
            declaration_text="أقر بعدم وجود تضارب مصالح",
            is_conflict_confirmed_false=True,
            declared_by=self.auditor,
        )
        engagement.status = EngagementStatus.IN_PROGRESS
        engagement.save()
        self.assertIsNotNone(Engagement.objects.get(pk=engagement.pk).started_at)

    def test_member_restricted_to_department_roles(self):
        engagement = self._engagement()
        viewer = make_user("watcher", role_code="viewer")
        with self.assertRaises(ValidationError):
            EngagementMember.objects.create(engagement=engagement, user=viewer, assigned_by=self.head)

    def test_declaration_is_append_only(self):
        engagement = self._engagement()
        member = EngagementMember.objects.create(engagement=engagement, user=self.auditor, assigned_by=self.head)
        declaration = IndependenceDeclaration.objects.create(
            engagement=engagement,
            member=member,
            declaration_text="أقر بعدم وجود تضارب مصالح",
            is_conflict_confirmed_false=True,
            declared_by=self.auditor,
        )
        declaration.declaration_text = "تعديل"
        with self.assertRaises(ValidationError):
            declaration.save()
        with self.assertRaises(ValidationError):
            declaration.delete()
        with self.assertRaises(ValidationError):
            IndependenceDeclaration.objects.update(declaration_text="x")
        with self.assertRaises(ValidationError):
            IndependenceDeclaration.objects.delete()

    def test_declaration_requires_no_conflict(self):
        engagement = self._engagement()
        member = EngagementMember.objects.create(engagement=engagement, user=self.auditor, assigned_by=self.head)
        with self.assertRaises(ValidationError):
            IndependenceDeclaration.objects.create(
                engagement=engagement,
                member=member,
                declaration_text="نص",
                is_conflict_confirmed_false=False,
                declared_by=self.auditor,
            )

    def test_program_created_as_draft_only(self):
        engagement = self._engagement()
        with self.assertRaises(ValidationError):
            WorkProgram.objects.create(engagement=engagement, status=ProgramStatus.APPROVED)

    def test_program_approval_requires_recorder(self):
        engagement = self._engagement()
        program = WorkProgram.objects.create(engagement=engagement, created_by=self.head)
        program.status = ProgramStatus.APPROVED
        with self.assertRaises(ValidationError):
            program.save()
        program.approved_by = self.head
        program.approved_at = timezone.now()
        program.save()
        self.assertEqual(WorkProgram.objects.get(pk=program.pk).status, ProgramStatus.APPROVED)

    def test_approved_program_cannot_revert_to_draft(self):
        engagement = self._engagement()
        program = WorkProgram.objects.create(engagement=engagement, created_by=self.head)
        program.status = ProgramStatus.APPROVED
        program.approved_by = self.head
        program.approved_at = timezone.now()
        program.save()
        program.status = ProgramStatus.DRAFT
        with self.assertRaises(ValidationError):
            program.save()

    def test_procedure_rejected_after_program_approval(self):
        engagement = self._engagement()
        program = WorkProgram.objects.create(engagement=engagement, created_by=self.head)
        WorkProgramProcedure.objects.create(work_program=program, sequence=1, description="مراجعة سياسات الوصول")
        program.status = ProgramStatus.APPROVED
        program.approved_by = self.head
        program.approved_at = timezone.now()
        program.save()
        with self.assertRaises(ValidationError):
            WorkProgramProcedure.objects.create(work_program=program, sequence=2, description="إجراء جديد")


class PlanItemDeleteGuardTests(TestCase):
    def setUp(self):
        self.head = make_user("chief2", role_code="head")
        self.supervisor = make_user("super2", role_code="supervisor")
        self.plan = self._effective_plan()
        self.item = self._plan_item()

    def _effective_plan(self, year=2027):
        plan = AnnualPlan.objects.create(year=year, title_ar="خطة 2027", created_by=self.head)
        plan.status = "internally_approved"
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.head
        plan.save()
        plan.external_decision_date = date(2027, 1, 15)
        plan.external_decision_ref = "قرار الإدارة العليا"
        plan.external_decision_recorded_by = self.head
        plan.external_decision_recorded_at = timezone.now()
        plan.status = "effective"
        plan.save()
        return plan

    def _plan_item(self):
        return PlanItem.objects.create(
            annual_plan=self.plan,
            sequence=1,
            activity_name="تدقيق الامتثال",
            quarter="q1",
            linked_entity=AuditableEntity.objects.create(name_ar="قسم الامتثال", entity_type="department"),
            audit_type="compliance",
            audit_method="desk",
            mandatory_reference=MandatoryReference.objects.get(code="cbi_instructions"),
            created_by=self.head,
            updated_by=self.head,
        )

    def test_delete_blocked_while_engagement_active(self):
        Engagement.objects.create(
            engagement_year=2027,
            sequence=next_sequence(2027),
            quarter="q1",
            plan_item=self.item,
            division="financial_audit",
            title_ar="مهمة مرتبطة",
            linked_entity=self.item.linked_entity,
            engagement_type="compliance",
            audit_method="desk",
            lead_supervisor=self.supervisor,
        )
        with self.assertRaises(ValidationError):
            self.item.delete()

    def test_delete_allowed_after_engagement_cancelled(self):
        engagement = Engagement.objects.create(
            engagement_year=2027,
            sequence=next_sequence(2027),
            quarter="q1",
            plan_item=self.item,
            division="financial_audit",
            title_ar="مهمة ملغاة",
            linked_entity=self.item.linked_entity,
            engagement_type="compliance",
            audit_method="desk",
            lead_supervisor=self.supervisor,
        )
        engagement.status = EngagementStatus.CANCELLED
        engagement.cancelled_reason = "إلغاء التكليف"
        engagement.save()
        self.item.delete()
        self.item.refresh_from_db()
        self.assertTrue(self.item.is_deleted)
