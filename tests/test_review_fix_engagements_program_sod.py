"""ع-05: فصل المهام في اعتماد برنامج العمل والخطة السنوية، وإسقاط الاعتماد عند تعديل الإجراءات بعده (PRD 9.3).
"""

import importlib

from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.engagements.models import ProgramStatus
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.planning.models import AnnualPlan
from apps.planning.models import PlanItem
from apps.workpapers.models import Workpaper

from tests.base import BaseUserTestCase
from tests.test_review_fix_engagements_atomic import EngagementFixtureMixin
from tests.test_review_fix_engagements_atomic import login


class WorkProgramSodTests(EngagementFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.make_fixture()
        self.program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        self.procedure = WorkProgramProcedure.objects.create(
            work_program=self.program,
            sequence=1,
            description="مراجعة مصفوفة الصلاحيات",
            created_by=self.supervisor,
            updated_by=self.supervisor,
        )
        self.approve_url = reverse("engagements:work_program_approve", args=[self.engagement.pk])

    def _approve(self, approver):
        self.program.status = ProgramStatus.APPROVED
        self.program.approved_by = approver
        self.program.approved_at = timezone.now()
        self.program.save()

    def test_program_creator_cannot_approve(self):
        WorkProgram.objects.filter(pk=self.program.pk).update(created_by=self.deputy)
        login(self.client, "deputy")
        self.client.post(self.approve_url)
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.DRAFT)
        self.assertIsNone(self.program.approved_by)

    def test_procedure_author_cannot_approve_and_other_head_can(self):
        login(self.client, "deputy")
        self.client.post(
            reverse("engagements:procedure_add", args=[self.engagement.pk]), {"sequence": "2", "description": "فحص سجلات الدخول"}
        )
        added = WorkProgramProcedure.objects.get(work_program=self.program, sequence=2)
        self.assertEqual(added.created_by, self.deputy)
        self.assertEqual(added.updated_by, self.deputy)
        response = self.client.get(reverse("engagements:work_program", args=[self.engagement.pk]))
        self.assertFalse(response.context["can_approve"])
        self.client.post(self.approve_url)
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.DRAFT)
        login(self.client, "chief")
        self.client.post(self.approve_url)
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.APPROVED)
        self.assertEqual(self.program.approved_by, self.head)

    def test_last_editor_cannot_approve(self):
        login(self.client, "chief")
        self.client.post(
            reverse("engagements:procedure_edit", args=[self.engagement.pk, self.procedure.pk]),
            {"sequence": "1", "description": "وصف عدّله المدير"},
        )
        self.procedure.refresh_from_db()
        self.assertEqual(self.procedure.updated_by, self.head)
        self.client.post(self.approve_url)
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.DRAFT)

    def test_remover_of_a_procedure_cannot_approve(self):
        extra = WorkProgramProcedure.objects.create(
            work_program=self.program, sequence=2, description="إجراء زائد", created_by=self.supervisor, updated_by=self.supervisor
        )
        login(self.client, "chief")
        self.client.post(reverse("engagements:procedure_remove", args=[self.engagement.pk, extra.pk]))
        extra.refresh_from_db()
        self.assertTrue(extra.is_deleted)
        self.assertEqual(extra.updated_by, self.head)
        self.client.post(self.approve_url)
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.DRAFT)

    def test_edit_after_approval_returns_to_draft_and_logs_old_and_new_text(self):
        self._approve(self.deputy)
        login(self.client, "planner")
        self.client.post(
            reverse("engagements:procedure_edit", args=[self.engagement.pk, self.procedure.pk]),
            {"sequence": "1", "description": "وصف معدَّل بعد الاعتماد", "change_reason": "تصحيح نطاق الإجراء"},
        )
        self.program.refresh_from_db()
        self.procedure.refresh_from_db()
        self.assertEqual(self.procedure.description, "وصف معدَّل بعد الاعتماد")
        self.assertEqual(self.program.status, ProgramStatus.DRAFT)
        self.assertIsNone(self.program.approved_by)
        self.assertIsNone(self.program.approved_at)
        event = AuditEvent.objects.get(event_code="work_program_procedure_changed")
        self.assertEqual(event.detail["old_description"], "مراجعة مصفوفة الصلاحيات")
        self.assertEqual(event.detail["new_description"], "وصف معدَّل بعد الاعتماد")
        self.assertEqual(event.detail["reason"], "تصحيح نطاق الإجراء")
        self.assertTrue(event.detail["program_returned_to_draft"])
        self.assertEqual(event.detail["previous_approved_by"], "deputy")
        login(self.client, "deputy")
        self.client.post(self.approve_url)
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.APPROVED)
        self.assertEqual(self.program.approved_by, self.deputy)

    def test_reorder_after_approval_returns_to_draft(self):
        self._approve(self.deputy)
        login(self.client, "planner")
        self.client.post(
            reverse("engagements:procedure_edit", args=[self.engagement.pk, self.procedure.pk]),
            {"sequence": "5", "description": "مراجعة مصفوفة الصلاحيات", "change_reason": "إعادة ترتيب"},
        )
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.DRAFT)
        event = AuditEvent.objects.get(event_code="work_program_procedure_changed")
        self.assertEqual(event.detail["old_sequence"], 1)
        self.assertEqual(event.detail["sequence"], 5)

    def test_unchanged_submission_after_approval_keeps_approval(self):
        self._approve(self.deputy)
        login(self.client, "planner")
        self.client.post(
            reverse("engagements:procedure_edit", args=[self.engagement.pk, self.procedure.pk]),
            {"sequence": "1", "description": "مراجعة مصفوفة الصلاحيات", "change_reason": "لا شيء"},
        )
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.APPROVED)
        self.assertEqual(self.program.approved_by, self.deputy)
        self.assertFalse(AuditEvent.objects.filter(event_code="work_program_procedure_changed").exists())

    def test_procedure_with_workpapers_cannot_be_removed_after_return_to_draft(self):
        Workpaper.objects.create(procedure=self.procedure, title_ar="ورقة عمل منفذة", prepared_by=self.auditor)
        self._approve(self.deputy)
        self.program.return_to_draft()
        login(self.client, "planner")
        self.client.post(reverse("engagements:procedure_remove", args=[self.engagement.pk, self.procedure.pk]))
        self.procedure.refresh_from_db()
        self.assertFalse(self.procedure.is_deleted)

    def test_plain_status_revert_still_refused_by_model(self):
        self._approve(self.deputy)
        self.program.status = ProgramStatus.DRAFT
        with self.assertRaises(ValidationError):
            self.program.save()
        self.program.refresh_from_db()
        self.program.return_to_draft()
        self.program.refresh_from_db()
        self.assertEqual(self.program.status, ProgramStatus.DRAFT)
        self.assertIsNone(self.program.approved_by)


class ProcedureAuthorBackfillTests(EngagementFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.make_fixture()
        self.program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)

    def test_backfill_uses_audit_trail_then_program_creator(self):
        migration = importlib.import_module("apps.engagements.migrations.0003_workprogramprocedure_authors")
        traced = WorkProgramProcedure.objects.create(work_program=self.program, sequence=1, description="له أثر")
        untraced = WorkProgramProcedure.objects.create(work_program=self.program, sequence=2, description="بلا أثر")
        record("work_program_updated", actor=self.deputy, object_type="WorkProgramProcedure", object_id=traced.pk, action="procedure_added")
        record("work_program_updated", actor=self.head, object_type="WorkProgramProcedure", object_id=traced.pk, action="procedure_edited")
        migration.backfill_procedure_authors(django_apps, None)
        traced.refresh_from_db()
        untraced.refresh_from_db()
        self.assertEqual(traced.created_by, self.deputy)
        self.assertEqual(traced.updated_by, self.head)
        self.assertEqual(untraced.created_by, self.supervisor)
        self.assertEqual(untraced.updated_by, self.supervisor)


class AnnualPlanSodTests(EngagementFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.make_fixture()
        self.draft = AnnualPlan.objects.create(year=2027, title_ar="خطة 2027", created_by=self.supervisor, updated_by=self.supervisor)
        self.plan_item = PlanItem.objects.create(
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
        self.url = reverse("planning:plan_internal_approve", args=[self.draft.pk])

    def test_plan_creator_head_cannot_approve(self):
        AnnualPlan.objects.filter(pk=self.draft.pk).update(created_by=self.head)
        login(self.client, "chief")
        response = self.client.get(reverse("planning:plan_detail", args=[self.draft.pk]))
        self.assertFalse(response.context["can_approve_internally"])
        self.client.post(self.url)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, "draft")
        self.assertIsNone(self.draft.internal_approved_by)

    def test_item_editor_head_cannot_approve_and_other_head_can(self):
        PlanItem.objects.filter(pk=self.plan_item.pk).update(updated_by=self.deputy)
        login(self.client, "deputy")
        self.client.post(self.url)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, "draft")
        login(self.client, "chief")
        self.client.post(self.url)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, "internally_approved")
        self.assertEqual(self.draft.internal_approved_by, self.head)
