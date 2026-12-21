"""ع-01: التغيير وحدث التدقيق في معاملة واحدة — فشل record() يتراجع عن التغيير (PRD B7/D4).

يغطي انتقال ورقة عمل والإتلاف؛ الملفات لا تُحذف إلا بعد ثبات المعاملة (تعديل المصفوفة في test_review_fix_evidence_rcm).
"""

import os
from unittest.mock import patch

from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record as real_record
from apps.engagements.models import (
    Engagement,
    EngagementMember,
    WorkProgram,
    WorkProgramProcedure,
    next_sequence,
)
from apps.findings.models import Finding
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.retention import destruction
from apps.retention.models import DestructionRecord, DestructionRequest
from apps.universe.models import AuditableEntity
from apps.workpapers.models import EvidenceFile, Status, Workpaper

from tests.base import BaseUserTestCase, make_user
from tests.test_retention_destruction import DestructionSetup
from tests.test_reports import _login_client

FAILURE = "audit service unavailable"


def _fail_on(target):
    def side_effect(event_code, *args, **kwargs):
        if event_code == target:
            raise RuntimeError(FAILURE)
        return real_record(event_code, *args, **kwargs)

    return side_effect


class WorkpaperAtomicityTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("wpa_head", "head")
        self.supervisor = make_user("wpa_sup", "supervisor")
        self.auditor = make_user("wpa_aud", "auditor")
        entity = AuditableEntity.objects.create(name_ar="قسم", entity_type="department")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق",
            quarter="q2",
            linked_entity=entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=MandatoryReference.objects.get(code="iso_27001"),
            planned_hours=10,
            created_by=self.head,
            updated_by=self.head,
        )
        engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة",
            linked_entity=entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=10,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=engagement, user=self.auditor)
        EngagementMember.objects.create(engagement=engagement, user=self.supervisor)
        program = WorkProgram.objects.create(engagement=engagement, created_by=self.supervisor)
        self.procedure = WorkProgramProcedure.objects.create(work_program=program, sequence=1, description="إجراء")
        self.workpaper = Workpaper.objects.create(
            procedure=self.procedure, title_ar="ورقة عمل", prepared_by=self.auditor, created_by=self.auditor
        )

    def test_submit_rolls_back_when_audit_fails(self):
        _login_client(self.client, "wpa_aud")
        with patch("apps.workpapers.views.record", side_effect=_fail_on("workpaper_submitted")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("workpapers:workpaper_submit", args=[self.workpaper.pk]))
        self.workpaper.refresh_from_db()
        self.assertEqual(self.workpaper.status, Status.DRAFT)
        self.assertIsNone(self.workpaper.submitted_at)

    def test_review_rolls_back_when_audit_fails(self):
        Workpaper.objects.filter(pk=self.workpaper.pk).update(status=Status.SUBMITTED_FOR_REVIEW)
        _login_client(self.client, "wpa_sup")
        with patch("apps.workpapers.views.record", side_effect=_fail_on("workpaper_reviewed")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("workpapers:workpaper_review", args=[self.workpaper.pk]), {"review_notes": "ملاحظات"}
                )
        self.workpaper.refresh_from_db()
        self.assertEqual(self.workpaper.status, Status.SUBMITTED_FOR_REVIEW)
        self.assertIsNone(self.workpaper.reviewed_by_id)

    def test_create_rolls_back_when_audit_fails(self):
        _login_client(self.client, "wpa_aud")
        with patch("apps.workpapers.views.record", side_effect=_fail_on("workpaper_created")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("workpapers:workpaper_create", args=[self.procedure.pk]), {"title_ar": "ورقة جديدة"}
                )
        self.assertFalse(Workpaper.objects.filter(title_ar="ورقة جديدة").exists())

    def test_stale_transition_is_rechecked_on_locked_row(self):
        """الحالة تُعاد قراءتها من الصف المقفل: نسخة قديمة في الذاكرة لا تُمرّر انتقالاً غير مسموح."""
        _login_client(self.client, "wpa_aud")
        self.client.post(reverse("workpapers:workpaper_submit", args=[self.workpaper.pk]))
        response = self.client.post(reverse("workpapers:workpaper_submit", args=[self.workpaper.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(AuditEvent.objects.filter(event_code="workpaper_submitted").count(), 1)


class DestructionAtomicityTests(DestructionSetup):
    def test_files_survive_and_nothing_changes_when_audit_fails(self):
        engagement = self.make_old_completed_engagement()
        evidence = EvidenceFile.objects.get(workpaper__procedure__work_program__engagement=engagement)
        evidence_path = evidence.file.path
        request = destruction.create_batch_request(engagement, self.auditor)
        destruction.approve_request(request, self.head)
        with self.captureOnCommitCallbacks(execute=True):
            with patch("apps.retention.destruction.audit_record", side_effect=_fail_on("destruction.execute")):
                with self.assertRaises(RuntimeError):
                    destruction.execute_request(request, self.supervisor)
        self.assertTrue(os.path.exists(evidence_path))
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.APPROVED)
        self.assertIsNone(request.executor_id)
        self.assertEqual(DestructionRecord.objects.count(), 0)
        self.assertEqual(Finding.objects.filter(engagement=engagement).count(), 1)
        self.assertTrue(EvidenceFile.objects.filter(pk=evidence.pk).exists())

    def test_files_removed_only_after_commit(self):
        engagement = self.make_old_completed_engagement()
        evidence_path = EvidenceFile.objects.get(workpaper__procedure__work_program__engagement=engagement).file.path
        request = destruction.create_batch_request(engagement, self.auditor)
        destruction.approve_request(request, self.head)
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            destruction.execute_request(request, self.supervisor)
            self.assertTrue(os.path.exists(evidence_path))
        # قد تُسجَّل استدعاءات أخرى بعد الالتزام (بريد التنبيهات، ن-41)؛ المهم ألا يُحذف الملف قبلها.
        self.assertTrue(callbacks)
        for callback in callbacks:
            callback()
        self.assertFalse(os.path.exists(evidence_path))

    def test_approve_rolls_back_when_audit_fails(self):
        request = self.make_request()
        with patch("apps.retention.destruction.audit_record", side_effect=_fail_on("destruction.approve")):
            with self.assertRaises(RuntimeError):
                destruction.approve_request(request, self.head)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.REQUESTED)
        self.assertIsNone(request.approver_id)

    def test_request_rolls_back_when_audit_fails(self):
        engagement = self.make_old_completed_engagement()
        with patch("apps.retention.destruction.audit_record", side_effect=_fail_on("destruction.request")):
            with self.assertRaises(RuntimeError):
                destruction.create_batch_request(engagement, self.auditor)
        self.assertFalse(DestructionRequest.objects.filter(engagement=engagement).exists())
