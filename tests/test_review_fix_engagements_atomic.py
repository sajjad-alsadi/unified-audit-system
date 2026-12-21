"""ع-01: حدث التدقيق يُكتب في معاملة التغيير نفسها في المهام وبرامج العمل والمهام الفرعية والخطة وعالم التدقيق.

فشل record() يجب أن يتراجع عن التغيير (فشل مغلق، PRD B7/D4).
"""

from datetime import date
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import EngagementStatus
from apps.engagements.models import ProgramStatus
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.engagements.models import next_sequence
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.tasks.models import Status as TaskStatus
from apps.tasks.models import Task
from apps.universe.models import AuditableEntity
from apps.universe.models import RiskAssessment

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now

AUDIT_FAILURE = "audit service unavailable"


def login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


def failing_record(target_event):
    from apps.auditlog.service import record as real_record

    def side_effect(event_code, *args, **kwargs):
        if event_code == target_event:
            raise RuntimeError(AUDIT_FAILURE)
        return real_record(event_code, *args, **kwargs)

    return side_effect


class EngagementFixtureMixin:
    """بيانات مشتركة: خطة فعّالة وبند ومهمة لشعبة التدقيق المالي يشرف عليها مسؤول الشعبة."""

    def make_fixture(self):
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.deputy = make_user("deputy", "head")
        self.supervisor = make_user("planner", "supervisor", division="financial_audit")
        self.it_supervisor = make_user("it_planner", "supervisor", division="it_payment_systems")
        self.auditor = make_user("auditor1", "auditor", division="financial_audit")
        self.auditor2 = make_user("auditor2", "auditor", division="financial_audit")
        self.entity = AuditableEntity.objects.create(name_ar="قسم المالية", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        self.plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.supervisor)
        self.plan.status = "internally_approved"
        self.plan.internal_approved_at = timezone.now()
        self.plan.internal_approved_by = self.head
        self.plan.save()
        self.plan.external_decision_date = date(2026, 1, 15)
        self.plan.external_decision_ref = "قرار الإدارة العليا"
        self.plan.external_decision_recorded_by = self.head
        self.plan.external_decision_recorded_at = timezone.now()
        self.plan.status = "effective"
        self.plan.save()
        self.item = PlanItem.objects.create(
            annual_plan=self.plan,
            sequence=1,
            activity_name="تدقيق العمليات المالية",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="financial",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=80,
            created_by=self.supervisor,
            updated_by=self.supervisor,
        )
        self.engagement = self.make_engagement()

    def make_engagement(self, **extra):
        defaults = dict(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=self.item,
            division="financial_audit",
            title_ar="مهمة تدقيق العمليات المالية",
            linked_entity=self.entity,
            engagement_type="financial",
            audit_method="desk",
            planned_hours=80,
            lead_supervisor=self.supervisor,
            created_by=self.supervisor,
            updated_by=self.supervisor,
        )
        defaults.update(extra)
        return Engagement.objects.create(**defaults)


class EngagementAtomicityTests(EngagementFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.make_fixture()

    def test_member_assign_rolls_back_when_audit_fails(self):
        login(self.client, "planner")
        with patch("apps.engagements.views.record", side_effect=failing_record("engagement_member_assigned")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("engagements:member_assign", args=[self.engagement.pk]),
                    {"user": str(self.auditor.pk), "role_in_team": "member"},
                )
        self.assertFalse(EngagementMember.objects.filter(engagement=self.engagement).exists())
        self.assertFalse(AuditEvent.objects.filter(event_code="engagement_member_assigned").exists())

    def test_engagement_edit_rolls_back_when_audit_fails(self):
        login(self.client, "planner")
        with patch("apps.engagements.views.record", side_effect=failing_record("engagement_updated")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("engagements:engagement_edit", args=[self.engagement.pk]),
                    {"division": "financial_audit", "title_ar": "عنوان معدل", "title_en": "", "objective": "", "scope": ""},
                )
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.title_ar, "مهمة تدقيق العمليات المالية")

    def test_status_transition_rolls_back_when_audit_fails(self):
        Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.IN_PROGRESS)
        login(self.client, "planner")
        with patch("apps.engagements.views.record", side_effect=failing_record("engagement_status_changed")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("engagements:engagement_under_review", args=[self.engagement.pk]))
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.status, EngagementStatus.IN_PROGRESS)

    def test_work_program_approve_rolls_back_when_audit_fails(self):
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        WorkProgramProcedure.objects.create(work_program=program, sequence=1, description="إجراء")
        login(self.client, "deputy")
        with patch("apps.engagements.views.record", side_effect=failing_record("work_program_approved")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("engagements:work_program_approve", args=[self.engagement.pk]))
        program.refresh_from_db()
        self.assertEqual(program.status, ProgramStatus.DRAFT)
        self.assertIsNone(program.approved_by)

    def test_procedure_add_rolls_back_when_audit_fails(self):
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        login(self.client, "planner")
        with patch("apps.engagements.views.record", side_effect=failing_record("work_program_updated")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("engagements:procedure_add", args=[self.engagement.pk]),
                    {"sequence": "1", "description": "إجراء جديد"},
                )
        self.assertFalse(WorkProgramProcedure.objects.filter(work_program=program).exists())


class TaskAtomicityTests(EngagementFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.make_fixture()
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        self.task = Task.objects.create(
            engagement=self.engagement,
            title_ar="مراجعة القيود",
            assignee=self.auditor,
            assigned_by=self.supervisor,
            due_date=date(2026, 5, 20),
            created_by=self.supervisor,
            updated_by=self.supervisor,
        )

    def test_task_create_rolls_back_when_audit_fails(self):
        login(self.client, "planner")
        with patch("apps.tasks.views.record", side_effect=failing_record("task_created")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("tasks:task_create", args=[self.engagement.pk]),
                    {"title_ar": "مهمة جديدة", "assignee": str(self.auditor.pk), "due_date": "2026-06-01"},
                )
        self.assertEqual(Task.objects.filter(engagement=self.engagement).count(), 1)

    def test_task_cancel_rolls_back_when_second_event_fails(self):
        login(self.client, "planner")
        with patch("apps.tasks.views.record", side_effect=failing_record("task_cancelled")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("tasks:task_cancel", args=[self.task.pk]), {"cancelled_reason": "لم تعد لازمة"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TaskStatus.ASSIGNED)
        self.assertFalse(AuditEvent.objects.filter(event_code="task_status_changed").exists())

    def test_task_start_rolls_back_when_audit_fails(self):
        login(self.client, "auditor1")
        with patch("apps.tasks.views.record", side_effect=failing_record("task_status_changed")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("tasks:task_start", args=[self.task.pk]))
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TaskStatus.ASSIGNED)
        self.assertIsNone(self.task.started_at)


class PlanningAtomicityTests(EngagementFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.make_fixture()
        self.draft = AnnualPlan.objects.create(year=2027, title_ar="خطة 2027", created_by=self.supervisor, updated_by=self.supervisor)
        PlanItem.objects.create(
            annual_plan=self.draft,
            sequence=1,
            activity_name="نشاط",
            quarter="q1",
            linked_entity=self.entity,
            audit_type="financial",
            audit_method="desk",
            mandatory_reference=self.reference,
            created_by=self.supervisor,
            updated_by=self.supervisor,
        )

    def test_internal_approval_rolls_back_when_audit_fails(self):
        login(self.client, "chief")
        with patch("apps.planning.views.record", side_effect=failing_record("annual_plan_internally_approved")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("planning:plan_internal_approve", args=[self.draft.pk]))
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, "draft")
        self.assertIsNone(self.draft.internal_approved_by)

    def test_item_create_rolls_back_when_audit_fails(self):
        login(self.client, "planner")
        data = {
            "sequence": "2",
            "activity_name": "نشاط إضافي",
            "quarter": "q3",
            "linked_entity": str(self.entity.pk),
            "audit_type": "financial",
            "audit_method": "desk",
            "mandatory_reference": str(self.reference.pk),
        }
        with patch("apps.planning.views.record", side_effect=failing_record("plan_item_created")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("planning:item_create", args=[self.draft.pk]), data)
        self.assertEqual(self.draft.items.count(), 1)

    def test_decision_rolls_back_including_archive_when_audit_fails(self):
        self.draft.status = "internally_approved"
        self.draft.internal_approved_at = timezone.now()
        self.draft.internal_approved_by = self.head
        self.draft.save()
        login(self.client, "chief")
        with patch("apps.planning.views.record", side_effect=failing_record("annual_plan_decision_recorded")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("planning:plan_record_decision", args=[self.draft.pk]),
                    {"external_decision_date": "2027-01-10", "external_decision_ref": "قرار"},
                )
        self.draft.refresh_from_db()
        self.plan.refresh_from_db()
        self.assertEqual(self.draft.status, "internally_approved")
        self.assertEqual(self.plan.status, "effective")


class UniverseAtomicityTests(EngagementFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.make_fixture()

    def test_entity_edit_rolls_back_when_audit_fails(self):
        login(self.client, "planner")
        with patch("apps.universe.views.record", side_effect=failing_record("entity_updated")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("universe:entity_edit", args=[self.entity.pk]),
                    {"name_ar": "اسم معدل", "name_en": "", "entity_type": "department", "parent": "", "description": "", "last_audit_date": ""},
                )
        self.entity.refresh_from_db()
        self.assertEqual(self.entity.name_ar, "قسم المالية")

    def test_entity_toggle_rolls_back_when_audit_fails(self):
        # ن-34: كيان المهمة المفتوحة لا يُعطَّل أصلاً، فيُختبر التراجع على كيان بلا مهام مفتوحة.
        entity = AuditableEntity.objects.create(name_ar="كيان بلا مهام", entity_type="department")
        login(self.client, "planner")
        with patch("apps.universe.views.record", side_effect=failing_record("entity_deactivated")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("universe:entity_toggle_active", args=[entity.pk]))
        entity.refresh_from_db()
        self.assertTrue(entity.is_active)

    def test_assessment_approve_rolls_back_when_audit_fails(self):
        assessment = RiskAssessment.objects.create(
            entity=self.entity,
            impact="medium",
            likelihood="high",
            override_reason="تركيبة غير معرفة.",
            created_by=self.supervisor,
        )
        login(self.client, "chief")
        with patch("apps.universe.views.record", side_effect=failing_record("risk_assessment_override_approved")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("universe:assessment_approve", args=[self.entity.pk, assessment.pk]))
        assessment.refresh_from_db()
        self.assertIsNone(assessment.approved_at)
        self.assertIsNone(assessment.approved_by)

    def test_entity_edit_logs_changed_fields(self):
        login(self.client, "planner")
        self.client.post(
            reverse("universe:entity_edit", args=[self.entity.pk]),
            {"name_ar": "اسم معدل", "name_en": "", "entity_type": "department", "parent": "", "description": "", "last_audit_date": ""},
        )
        event = AuditEvent.objects.filter(event_code="entity_updated").latest("created_at")
        self.assertEqual(event.detail["changed_fields"], ["name_ar"])
