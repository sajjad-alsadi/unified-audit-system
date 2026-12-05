from datetime import date

from django.core.exceptions import ValidationError

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.engagements.models import next_sequence
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.tasks.models import Task
from apps.universe.models import AuditableEntity
from apps.workpapers.models import STATUS_TRANSITIONS
from apps.workpapers.models import Status
from apps.workpapers.models import Workpaper

from tests.base import BaseUserTestCase
from tests.base import make_user


class WorkpaperModelTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.auditor2 = make_user("auditor2", "auditor")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=120,
            created_by=self.head,
            updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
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
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        self.procedure = WorkProgramProcedure.objects.create(
            work_program=program,
            sequence=1,
            description="مراجعة مصفوفة الصلاحيات",
        )
        self.task = Task.objects.create(
            engagement=self.engagement,
            title_ar="مراجعة مصفوفة الصلاحيات",
            assignee=self.auditor,
            assigned_by=self.supervisor,
            due_date=date(2027, 6, 1),
            planned_hours=8,
            created_by=self.supervisor,
            updated_by=self.supervisor,
        )

    def _workpaper(self, **extra):
        defaults = dict(
            procedure=self.procedure,
            title_ar="اختبار عناصر التحكم في الوصول",
            prepared_by=self.auditor,
            created_by=self.auditor,
            updated_by=self.auditor,
        )
        defaults.update(extra)
        return Workpaper(**defaults)

    def test_created_as_draft_with_mandatory_title(self):
        workpaper = self._workpaper()
        workpaper.save()
        self.assertEqual(workpaper.status, Status.DRAFT)
        self.assertEqual(workpaper.classification, "secret")
        self.assertEqual(workpaper.circulation_scope, "limited_distribution")
        with self.assertRaises(ValidationError):
            self._workpaper(title_ar="   ").save()

    def test_creation_rejected_for_terminal_engagement_status(self):
        self.engagement.status = "cancelled"
        self.engagement.cancelled_reason = "إلغاء لاختبار الحالة الختامية"
        self.engagement.save()
        with self.assertRaises(ValidationError):
            self._workpaper().save()

    def test_creation_only_as_draft(self):
        with self.assertRaises(ValidationError):
            self._workpaper(status=Status.REVIEWED).save()

    def test_status_transitions_match_spec(self):
        self.assertEqual(
            STATUS_TRANSITIONS,
            {
                Status.DRAFT: {Status.SUBMITTED_FOR_REVIEW},
                Status.SUBMITTED_FOR_REVIEW: {Status.REVIEWED, Status.RETURNED_FOR_REVISION},
                Status.RETURNED_FOR_REVISION: {Status.DRAFT},
                Status.REVIEWED: {Status.RETURNED_FOR_REVISION},
            },
        )

    def test_submit_stamps_submitted_at(self):
        workpaper = self._workpaper()
        workpaper.save()
        workpaper.status = Status.SUBMITTED_FOR_REVIEW
        workpaper.save()
        self.assertIsNotNone(workpaper.submitted_at)

    def test_review_requires_reviewer_and_stamps_time(self):
        workpaper = self._workpaper()
        workpaper.save()
        workpaper.status = Status.SUBMITTED_FOR_REVIEW
        workpaper.save()
        workpaper.status = Status.REVIEWED
        with self.assertRaises(ValidationError):
            workpaper.save()
        workpaper.reviewed_by = self.supervisor
        workpaper.save()
        self.assertIsNotNone(workpaper.reviewed_at)

    def test_return_requires_reason(self):
        workpaper = self._workpaper()
        workpaper.save()
        workpaper.status = Status.SUBMITTED_FOR_REVIEW
        workpaper.save()
        workpaper.status = Status.RETURNED_FOR_REVISION
        with self.assertRaises(ValidationError):
            workpaper.save()
        workpaper.return_reason = "الأدلة غير كافية لتغطية الإجراء"
        workpaper.save()
        self.assertEqual(workpaper.status, Status.RETURNED_FOR_REVISION)

    def test_returned_resume_to_draft(self):
        workpaper = self._workpaper()
        workpaper.save()
        workpaper.status = Status.SUBMITTED_FOR_REVIEW
        workpaper.return_reason = ""
        workpaper.save()
        workpaper.status = Status.RETURNED_FOR_REVISION
        workpaper.return_reason = "الأدلة غير كافية"
        workpaper.save()
        workpaper.status = Status.DRAFT
        workpaper.return_reason = ""
        workpaper.save()
        self.assertEqual(workpaper.status, Status.DRAFT)

    def test_reviewed_can_be_returned_with_reason(self):
        workpaper = self._workpaper()
        workpaper.save()
        workpaper.status = Status.SUBMITTED_FOR_REVIEW
        workpaper.save()
        workpaper.status = Status.REVIEWED
        workpaper.reviewed_by = self.supervisor
        workpaper.save()
        workpaper.status = Status.RETURNED_FOR_REVISION
        workpaper.return_reason = "ظهور أدلة جديدة بعد المراجعة"
        workpaper.save()
        self.assertEqual(workpaper.status, Status.RETURNED_FOR_REVISION)

    def test_illegal_transitions_rejected(self):
        workpaper = self._workpaper()
        workpaper.save()
        workpaper.status = Status.SUBMITTED_FOR_REVIEW
        workpaper.save()
        workpaper.status = Status.REVIEWED
        workpaper.reviewed_by = self.supervisor
        workpaper.save()
        workpaper.status = Status.DRAFT
        with self.assertRaises(ValidationError):
            workpaper.save()
        workpaper.status = Status.REVIEWED
        workpaper.reviewed_by = self.supervisor
        workpaper.save()
        workpaper.status = Status.SUBMITTED_FOR_REVIEW
        with self.assertRaises(ValidationError):
            workpaper.save()

    def test_draft_cannot_jump_to_reviewed(self):
        workpaper = self._workpaper()
        workpaper.save()
        workpaper.status = Status.REVIEWED
        workpaper.reviewed_by = self.supervisor
        with self.assertRaises(ValidationError):
            workpaper.save()

    def test_no_hard_delete(self):
        workpaper = self._workpaper()
        workpaper.save()
        with self.assertRaises(ValidationError):
            workpaper.delete()

    def test_archive_only_in_draft(self):
        workpaper = self._workpaper()
        workpaper.save()
        workpaper.archive(self.auditor)
        workpaper.refresh_from_db()
        self.assertTrue(workpaper.is_deleted)
        workpaper2 = self._workpaper(title_ar="ورقة ثانية")
        workpaper2.save()
        workpaper2.status = Status.SUBMITTED_FOR_REVIEW
        workpaper2.save()
        with self.assertRaises(ValidationError):
            workpaper2.archive(self.auditor)

    def test_engagement_property_via_procedure(self):
        workpaper = self._workpaper()
        workpaper.save()
        self.assertEqual(workpaper.engagement, self.engagement)
