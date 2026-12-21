"""م-27: ربط إجراءات برنامج العمل بالمصفوفة يُسجَّل ويُمنع على البرنامج المعتمد، ونسخ المصفوفة يتحقق من النوع
ويُمنع نسخ ثانٍ في المهمة الواحدة (PRD M8-01/02، D-17، 9.3)."""

from unittest import mock

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.engagements.models import ProgramStatus, WorkProgram, WorkProgramProcedure
from apps.rcm import services
from apps.rcm.models import EngagementProcedure, EngagementRisk

from tests.test_rcm import RcmBaseCase


class WorkProgramLinkTests(RcmBaseCase):
    def setUp(self):
        super().setUp()
        self._approve()
        services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        self.rcm_procedure = EngagementProcedure.objects.get(engagement=self.engagement)
        self.program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.head)
        self.work_procedure = WorkProgramProcedure.objects.create(
            work_program=self.program, sequence=1, description="إجراء برنامج العمل", created_by=self.head
        )

    def _approve_program(self):
        WorkProgram.objects.filter(pk=self.program.pk).update(
            status=ProgramStatus.APPROVED, approved_by=self.head2, approved_at=timezone.now()
        )

    def test_link_records_audit_event(self):
        services.link_work_program_procedure(self.work_procedure, self.rcm_procedure, self.supervisor)
        event = AuditEvent.objects.get(event_code="work_program_updated", object_id=str(self.work_procedure.pk))
        self.assertEqual(event.detail["rcm_procedure_id"], str(self.rcm_procedure.pk))
        self.assertIsNone(event.detail["previous_rcm_procedure_id"])
        self.work_procedure.refresh_from_db()
        self.assertEqual(self.work_procedure.updated_by_id, self.supervisor.pk)

    def test_link_rolled_back_when_record_fails(self):
        with mock.patch("apps.rcm.services.record", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                services.link_work_program_procedure(self.work_procedure, self.rcm_procedure, self.supervisor)
        self.work_procedure.refresh_from_db()
        self.assertIsNone(self.work_procedure.rcm_procedure_id)

    def test_link_refused_on_approved_program(self):
        self._approve_program()
        with self.assertRaises(ValidationError):
            services.link_work_program_procedure(self.work_procedure, self.rcm_procedure, self.supervisor)
        self.work_procedure.refresh_from_db()
        self.assertIsNone(self.work_procedure.rcm_procedure_id)

    def test_link_view_on_approved_program_is_refused(self):
        from apps.engagements.models import EngagementMember

        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        self._approve_program()
        from tests.test_reports import _login_client

        _login_client(self.client, "rcm_sup")
        response = self.client.post(
            reverse("rcm:link_work_procedure", args=[self.engagement.pk]),
            {"work_procedure": str(self.work_procedure.pk), "rcm_procedure": str(self.rcm_procedure.pk)},
        )
        self.assertEqual(response.status_code, 302)
        self.work_procedure.refresh_from_db()
        self.assertIsNone(self.work_procedure.rcm_procedure_id)

    def test_link_refused_for_deleted_work_procedure(self):
        WorkProgramProcedure.objects.filter(pk=self.work_procedure.pk).update(is_deleted=True)
        with self.assertRaises(ValidationError):
            services.link_work_program_procedure(self.work_procedure, self.rcm_procedure, self.supervisor)


class CopyGuardTests(RcmBaseCase):
    def test_copy_refuses_mismatched_audit_type(self):
        self._approve()
        self.template.audit_type = "financial"
        self.template.save(update_fields=["audit_type"])
        self.version.refresh_from_db()
        with self.assertRaises(ValueError):
            services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        self.assertFalse(EngagementRisk.objects.filter(engagement=self.engagement).exists())

    def test_second_matrix_in_same_engagement_refused(self):
        self._approve()
        services.copy_to_engagement(self.version, self.engagement, self.supervisor)
        other_template, other_version = services.create_template(self.supervisor, "قالب آخر", "technical")
        risk = services.add_risk(self.supervisor, other_version, 1, "خطر آخر")
        services.add_control(self.supervisor, risk, 1, "ضابط آخر")
        services.submit_review(other_version, self.supervisor)
        services.record_review(other_version, self.head)
        services.approve_version(other_version, self.head2)
        with self.assertRaises(ValueError):
            services.copy_to_engagement(other_version, self.engagement, self.supervisor)
        self.assertEqual(EngagementRisk.objects.filter(engagement=self.engagement).count(), 1)

    def test_copy_refuses_deleted_template(self):
        self._approve()
        self.template.is_deleted = True
        self.template.save(update_fields=["is_deleted"])
        with self.assertRaises(ValueError):
            services.copy_to_engagement(self.version, self.engagement, self.supervisor)
