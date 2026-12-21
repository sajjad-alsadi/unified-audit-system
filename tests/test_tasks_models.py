from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import next_sequence
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.tasks.models import STATUS_TRANSITIONS
from apps.tasks.models import Status
from apps.tasks.models import Task
from apps.universe.models import AuditableEntity

from tests.base import BaseUserTestCase
from tests.base import make_user


class TaskModelTests(BaseUserTestCase):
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
        self.member = EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)

    def _task(self, **extra):
        defaults = dict(
            engagement=self.engagement,
            title_ar="مراجعة مصفوفة الصلاحيات",
            assignee=self.auditor,
            assigned_by=self.supervisor,
            due_date=date(2026, 5, 20),
            planned_hours=8,
            created_by=self.supervisor,
            updated_by=self.supervisor,
        )
        defaults.update(extra)
        return Task(**defaults)

    def test_created_as_assigned_with_mandatory_due_date(self):
        task = self._task()
        task.save()
        task.refresh_from_db()
        self.assertEqual(task.status, Status.ASSIGNED)
        self.assertEqual(task.due_date, date(2026, 5, 20))
        self.assertIsNone(task.started_at)

    def test_refuses_creation_in_non_assigned_status(self):
        with self.assertRaises(ValidationError):
            self._task(status=Status.DONE, actual_hours=5).save()

    def test_due_date_is_mandatory(self):
        with self.assertRaises(ValidationError) as ctx:
            self._task(due_date=None).save()
        self.assertIn("due_date", ctx.exception.message_dict)

    def test_assignee_must_be_engagement_team_member(self):
        outsider = make_user("outsider", "auditor")
        with self.assertRaises(ValidationError) as ctx:
            self._task(assignee=outsider).save()
        self.assertIn("assignee", ctx.exception.message_dict)

    def test_undefined_transitions_are_rejected(self):
        task = self._task()
        task.save()
        task.status = Status.DONE
        task.actual_hours = 4
        with self.assertRaises(ValidationError):
            task.save()
        task.status = Status.CANCELLED
        task.cancelled_reason = "تغيير نطاق المهمة"
        task.save()
        task.status = Status.ASSIGNED
        with self.assertRaises(ValidationError):
            task.save()

    def test_blocked_requires_reason_model_and_db(self):
        task = self._task()
        task.save()
        task.status = Status.BLOCKED
        with self.assertRaises(ValidationError) as ctx:
            task.save()
        self.assertIn("blocked_reason", ctx.exception.message_dict)
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                Task.objects.filter(pk=task.pk).update(status=Status.BLOCKED)

    def test_cancelled_requires_reason_model_and_db(self):
        task = self._task()
        task.save()
        task.status = Status.CANCELLED
        with self.assertRaises(ValidationError) as ctx:
            task.save()
        self.assertIn("cancelled_reason", ctx.exception.message_dict)
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                Task.objects.filter(pk=task.pk).update(status=Status.CANCELLED)

    def test_done_requires_actual_hours_model_and_db(self):
        task = self._task()
        task.save()
        task.status = Status.IN_PROGRESS
        task.save()
        self.assertIsNotNone(task.started_at)
        task.status = Status.DONE
        with self.assertRaises(ValidationError) as ctx:
            task.save()
        self.assertIn("actual_hours", ctx.exception.message_dict)
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                Task.objects.filter(pk=task.pk).update(status=Status.DONE)
        task.actual_hours = 6
        task.save()
        self.assertIsNotNone(task.completed_at)

    def test_reopen_from_done_requires_reason(self):
        task = self._task()
        task.save()
        task.status = Status.IN_PROGRESS
        task.save()
        task.status = Status.DONE
        task.actual_hours = 6
        task.save()
        task.status = Status.IN_PROGRESS
        with self.assertRaises(ValidationError) as ctx:
            task.save()
        self.assertIn("reopen_reason", ctx.exception.message_dict)
        task.reopen_reason = "خطأ في تسجيل الساعات"
        task.save()
        self.assertEqual(task.status, Status.IN_PROGRESS)
        # ن-27: إعادة الفتح تمسح تاريخ الإنجاز السابق فلا يبقى قديماً على مهمة مفتوحة.
        self.assertIsNone(task.completed_at)

    def test_protect_on_engagement_and_assignee(self):
        task = self._task()
        task.save()
        with self.assertRaises(ProtectedError):
            Engagement.objects.filter(pk=self.engagement.pk).delete()
        with self.assertRaises(ProtectedError):
            self.auditor.delete()

    def test_no_hard_delete(self):
        task = self._task()
        task.save()
        with self.assertRaises(ValidationError):
            task.delete()
        self.assertTrue(Task.objects.filter(pk=task.pk).exists())

    def test_is_overdue_flag(self):
        task = self._task(due_date=date(2020, 1, 1))
        task.save()
        self.assertTrue(task.is_overdue)
        task.status = Status.CANCELLED
        task.cancelled_reason = "خرج عن النطاق"
        task.save()
        self.assertFalse(task.is_overdue)

    def test_transition_matrix_reference(self):
        self.assertEqual(STATUS_TRANSITIONS[Status.ASSIGNED], {Status.IN_PROGRESS, Status.BLOCKED, Status.CANCELLED})
        self.assertEqual(STATUS_TRANSITIONS[Status.IN_PROGRESS], {Status.DONE, Status.BLOCKED, Status.CANCELLED})
        self.assertEqual(STATUS_TRANSITIONS[Status.BLOCKED], {Status.IN_PROGRESS, Status.CANCELLED})
        self.assertEqual(STATUS_TRANSITIONS[Status.DONE], {Status.IN_PROGRESS})
        self.assertEqual(STATUS_TRANSITIONS[Status.CANCELLED], set())
