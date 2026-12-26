from datetime import date

from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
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


class WorkProgramViewTests(BaseUserTestCase):
    def test_engagement_number_in_the_heading_is_isolated(self):
        """بلا عزل يُعرض 3-3-2026 في العنوان العربي معكوساً 2026-3-3."""
        _login(self.client, "chief")
        url = reverse("engagements:work_program", args=[self.engagement.pk])
        for prefix, heading in (("", "برنامج العمل"), ("/en", "Work program")):
            with self.subTest(prefix=prefix):
                page = self.client.get(prefix + url)
                self.assertContains(page, f"<h1>{heading} — <bdi>{self.engagement.engagement_number}</bdi></h1>")

    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.deputy = make_user("deputy", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        self.plan = self._effective_plan()
        self.item = self._plan_item()
        self.engagement = self._engagement()
        self.program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)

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
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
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

    def _procedure(self, sequence=1, description="مراجعة مصفوفة الصلاحيات"):
        return WorkProgramProcedure.objects.create(
            work_program=self.program,
            sequence=sequence,
            description=description,
        )

    def _approve_program(self, approver):
        self.program.status = ProgramStatus.APPROVED
        self.program.approved_by = approver
        self.program.approved_at = timezone.now()
        self.program.save()

    def test_work_program_page_renders_for_supervisor(self):
        _login(self.client, "planner")
        response = self.client.get(reverse("engagements:work_program", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "برنامج العمل")

    def test_creator_makes_draft_and_adds_procedure_with_events(self):
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:procedure_add", args=[self.engagement.pk]), {
            "sequence": "1",
            "description": "مراجعة مصفوفة الصلاحيات",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(WorkProgramProcedure.objects.filter(work_program=self.program, sequence=1).exists())
        self.assertInAuditLog("work_program_updated", username="planner")

    def test_duplicate_sequence_refused(self):
        self._procedure(sequence=1)
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:procedure_add", args=[self.engagement.pk]), {
            "sequence": "1",
            "description": "إجراء مكرر",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(WorkProgramProcedure.objects.filter(work_program=self.program).count(), 1)

    def test_approve_separation_of_duties_and_head_only(self):
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:work_program_approve", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 302)
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.DRAFT)
        _login(self.client, "chief")
        response = self.client.post(reverse("engagements:work_program_approve", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 302)
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.DRAFT)
        _login(self.client, "deputy")
        response = self.client.post(reverse("engagements:work_program_approve", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 302)
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.APPROVED)
        self.assertEqual(self.program.approved_by, self.deputy)
        self.assertIsNotNone(self.program.approved_at)
        self.assertInAuditLog("work_program_approved", username="deputy")

    def test_no_add_after_approval(self):
        self._approve_program(self.deputy)
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:procedure_add", args=[self.engagement.pk]), {
            "sequence": "9",
            "description": "إجراء بعد الاعتماد",
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(WorkProgramProcedure.objects.filter(sequence=9).exists())

    def test_edit_after_approval_requires_reason(self):
        procedure = self._procedure(sequence=1)
        self._approve_program(self.deputy)
        _login(self.client, "planner")
        response = self.client.post(
            reverse("engagements:procedure_edit", args=[self.engagement.pk, procedure.pk]),
            {"sequence": "1", "description": "وصف معدَّل", "change_reason": ""},
        )
        self.assertEqual(response.status_code, 302)
        procedure.refresh_from_db()
        self.assertEqual(procedure.description, "مراجعة مصفوفة الصلاحيات")
        response = self.client.post(
            reverse("engagements:procedure_edit", args=[self.engagement.pk, procedure.pk]),
            {"sequence": "1", "description": "وصف معدَّل", "change_reason": "أخطأ المدقق في وصف الإجراء"},
        )
        self.assertEqual(response.status_code, 302)
        procedure.refresh_from_db()
        self.assertEqual(procedure.description, "وصف معدَّل")
        self.assertInAuditLog("work_program_procedure_changed", username="planner")

    def test_remove_after_approval_refused_and_draft_allowed(self):
        procedure = self._procedure(sequence=1)
        self._approve_program(self.deputy)
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:procedure_remove", args=[self.engagement.pk, procedure.pk]))
        self.assertEqual(response.status_code, 302)
        procedure.refresh_from_db()
        self.assertFalse(procedure.is_deleted)
        draft_engagement = self._engagement(sequence=next_sequence(2026), title_ar="مهمة ثانية")
        draft_program = WorkProgram.objects.create(engagement=draft_engagement, created_by=self.supervisor)
        draft_procedure = WorkProgramProcedure.objects.create(
            work_program=draft_program, sequence=1, description="إجراء في مسودة"
        )
        response = self.client.post(reverse("engagements:procedure_remove", args=[draft_engagement.pk, draft_procedure.pk]))
        self.assertEqual(response.status_code, 302)
        draft_procedure.refresh_from_db()
        self.assertTrue(draft_procedure.is_deleted)

    def test_start_gate_passes_end_to_end_after_approval(self):
        self._approve_program(self.deputy)
        member = EngagementMember.objects.create(
            engagement=self.engagement,
            user=self.auditor,
            role_in_team="member",
            assigned_by=self.supervisor,
        )
        IndependenceDeclaration.objects.create(
            engagement=self.engagement,
            member=member,
            declaration_text="نص الإقرار",
            no_conflict_confirmed=True,
            declared_by=self.auditor,
        )
        _login(self.client, "planner")
        response = self.client.post(reverse("engagements:engagement_start", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 302)
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.status, EngagementStatus.IN_PROGRESS)
        self.assertIsNotNone(self.engagement.started_at)
        self.assertInAuditLog("engagement_status_changed", username="planner")
