import shutil
import tempfile
from datetime import timedelta
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override as translation_override

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import Role, RolePermission
from apps.engagements.models import (
    Engagement,
    EngagementMember,
    EngagementStatus,
    WorkProgram,
    WorkProgramProcedure,
    next_sequence,
)
from apps.findings.models import (
    Finding,
    FindingType,
    FollowupRound,
    FollowupRoundStatus,
    Impact,
    Likelihood,
    Recommendation,
    RiskCategory,
    Source,
    Status,
    RootCauseCategory,
)
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.responses.models import ManagementResponse, ResponseAttachment, Stance
from apps.retention import destruction
from apps.retention.models import DestructionRecord, DestructionRequest, RetentionCategory
from apps.universe.models import AuditableEntity
from apps.workpapers.models import EvidenceFile, Workpaper

from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now

TEN_YEARS = timedelta(days=365 * 10)

_MEDIA_ROOT = tempfile.mkdtemp(prefix="destruction-media-")


def _login(client, user):
    client.logout()
    client.post(reverse("accounts:login"), {"username": user.username, "password": TEST_PASSWORD})
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


@override_settings(MEDIA_ROOT=_MEDIA_ROOT)
class DestructionSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(shutil.rmtree, _MEDIA_ROOT, ignore_errors=True)
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.sysadmin = make_user("sysadmin1", "sysadmin")
        self.auditee = make_user("client1", "auditee")
        self.entity = AuditableEntity.objects.create(
            name_ar="قسم تقنية المعلومات", entity_type="department"
        )
        self.reference = MandatoryReference.objects.get(code="iso_27001")

    def make_engagement(self):
        if not hasattr(self, "_plan"):
            self._plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
            self._plan_item = PlanItem.objects.create(
                annual_plan=self._plan,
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
        return Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=self._plan_item,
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

    def populate(self, engagement, with_response_chain=True):
        EngagementMember.objects.create(engagement=engagement, user=self.auditor)
        EngagementMember.objects.create(engagement=engagement, user=self.supervisor)
        program = WorkProgram.objects.create(engagement=engagement, created_by=self.supervisor)
        procedure = WorkProgramProcedure.objects.create(
            work_program=program, sequence=1, description="مراجعة مصفوفة الصلاحيات"
        )
        workpaper = Workpaper.objects.create(
            procedure=procedure,
            title_ar="ورقة عمل مراجعة الصلاحيات",
            prepared_by=self.auditor,
        )
        evidence = EvidenceFile.objects.create(
            workpaper=workpaper,
            file=SimpleUploadedFile("ev.pdf", b"%PDF-1.4 destruction-test", "application/pdf"),
            original_filename="ev.pdf",
            content_type="application/pdf",
            size_bytes=26,
            sha256="b" * 64,
            pan_attestation=True,
            uploaded_by=self.auditor,
        )
        finding = Finding.objects.create(
            engagement=engagement,
            title_ar="غياب مصفوفة صلاحيات مُحدَّثة",
            finding_type=FindingType.DESIGN_DEFICIENCY,
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُحدَّث المصفوفة منذ عامين.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="وصول غير مُصرَّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَّثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنويًا.",
            prepared_by=self.auditor,
        )
        recommendation = Recommendation.objects.create(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يوصى بتحديث مصفوفة الصلاحيات واعتمادها سنويًا.",
        )
        response_obj = None
        attachment = None
        followup = None
        if with_response_chain:
            Finding.objects.filter(pk=finding.pk).update(status=Status.AWAITING_RESPONSE)
            finding.refresh_from_db()
            response_obj = ManagementResponse.objects.create(
                finding=finding,
                stance=Stance.OBJECT,
                objection_justification="لدينا مصفوفة سابقة قيد الاعتماد.",
                response_deadline=timezone.now() + timedelta(days=7),
                submitted_by=self.auditee,
            )
            attachment = ResponseAttachment.objects.create(
                response=response_obj,
                file=SimpleUploadedFile("att.pdf", b"%PDF-1.4 attachment", "application/pdf"),
                original_name="att.pdf",
                content_type="application/pdf",
                size_bytes=19,
                uploaded_by=self.auditee,
            )
            followup = FollowupRound.objects.create(
                recommendation=recommendation,
                status=FollowupRoundStatus.IN_PROGRESS,
                created_by=self.head,
            )
        return {
            "workpaper": workpaper,
            "evidence": evidence,
            "finding": finding,
            "recommendation": recommendation,
            "response": response_obj,
            "attachment": attachment,
            "followup": followup,
        }

    def complete(self, engagement, closed_at):
        Engagement.objects.filter(pk=engagement.pk).update(
            status=EngagementStatus.COMPLETED,
            started_at=closed_at - timedelta(days=30),
            completed_at=closed_at,
        )
        engagement.refresh_from_db()

    def make_old_completed_engagement(self, with_data=True):
        engagement = self.make_engagement()
        if with_data:
            self.populate(engagement)
        self.complete(engagement, timezone.now() - TEN_YEARS - timedelta(days=30))
        return engagement

    def make_request(self, requested_by=None, engagement=None, with_data=True):
        requested_by = requested_by or self.auditor
        if engagement is None:
            engagement = self.make_old_completed_engagement(with_data=with_data)
        return destruction.create_batch_request(engagement, requested_by)


class ApproveDestructionSeedTests(DestructionSetup):
    def test_approve_destruction_permission_head_only(self):
        self.assertTrue(
            RolePermission.objects.filter(role__code="head", permission__code="retention.approve_destruction").exists()
        )
        for code in ("supervisor", "auditor", "viewer", "sysadmin", "auditee"):
            self.assertFalse(
                RolePermission.objects.filter(role__code=code, permission__code="retention.approve_destruction").exists(),
                code,
            )


class BatchRequestTests(DestructionSetup):
    def test_create_batch_request_snapshots_eligible_items(self):
        engagement = self.make_old_completed_engagement()
        request = destruction.create_batch_request(engagement, self.auditor)
        self.assertEqual(request.status, DestructionRequest.Status.REQUESTED)
        self.assertEqual(request.engagement_number, engagement.engagement_number)
        self.assertEqual(request.requested_by, self.auditor)
        kinds = set(request.items.values_list("kind", flat=True))
        self.assertEqual(
            kinds,
            {"finding", "recommendation", "followup_round", "management_response", "response_attachment", "workpaper", "evidence_file"},
        )
        self.assertEqual(request.items.count(), 7)

    def test_create_request_rejects_recently_completed(self):
        engagement = self.make_engagement()
        self.populate(engagement)
        self.complete(engagement, timezone.now() - timedelta(days=365))
        with self.assertRaises(Exception):
            destruction.create_batch_request(engagement, self.auditor)

    def test_create_request_rejects_regulatory_hold(self):
        engagement = self.make_old_completed_engagement()
        finding = Finding.objects.filter(engagement=engagement).first()
        Finding.objects.filter(pk=finding.pk).update(regulatory_hold=True)
        with self.assertRaises(Exception):
            destruction.create_batch_request(engagement, self.auditor)

    def test_create_request_rejects_engagement_without_eligible_items(self):
        engagement = self.make_old_completed_engagement(with_data=False)
        with self.assertRaises(Exception):
            destruction.create_batch_request(engagement, self.auditor)

    def test_create_request_rejects_second_active_request(self):
        engagement = self.make_old_completed_engagement()
        destruction.create_batch_request(engagement, self.auditor)
        with self.assertRaises(Exception):
            destruction.create_batch_request(engagement, self.supervisor)

    def test_request_create_view_permissions(self):
        engagement = self.make_old_completed_engagement()
        url = reverse("retention:request_create", args=[engagement.engagement_number])
        _login(self.client, self.auditor)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(DestructionRequest.objects.count(), 1)

        _login(self.client, self.sysadmin)
        engagement2 = self.make_old_completed_engagement()
        response = self.client.post(reverse("retention:request_create", args=[engagement2.engagement_number]))
        self.assertEqual(response.status_code, 403)

        self.client.logout()
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("accounts:login")))


class ApprovalTests(DestructionSetup):
    def test_head_approves_request(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.APPROVED)
        self.assertEqual(request.approver, self.head)
        self.assertIsNotNone(request.approved_at)

    def test_requestor_cannot_approve_own_request(self):
        request = self.make_request(requested_by=self.head)
        with self.assertRaises(Exception):
            destruction.approve_request(request, self.head)

    def test_non_head_cannot_approve(self):
        request = self.make_request()
        with self.assertRaises(Exception):
            destruction.approve_request(request, self.supervisor)

    def test_approve_blocked_when_hold_applied_after_request(self):
        engagement = self.make_old_completed_engagement()
        request = destruction.create_batch_request(engagement, self.auditor)
        finding = Finding.objects.filter(engagement=engagement).first()
        Finding.objects.filter(pk=finding.pk).update(regulatory_hold=True)
        with self.assertRaises(Exception):
            destruction.approve_request(request, self.head)


class RejectionTests(DestructionSetup):
    def test_reject_requires_reason(self):
        request = self.make_request()
        with self.assertRaises(Exception):
            destruction.reject_request(request, self.head, "   ")

    def test_rejected_request_is_locked(self):
        request = self.make_request()
        destruction.reject_request(request, self.head, "بعد مراجعة لجنة الاحتفاظ")
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.REJECTED)
        self.assertEqual(request.rejection_reason, "بعد مراجعة لجنة الاحتفاظ")
        with self.assertRaises(Exception):
            destruction.approve_request(request, self.head)


class ExecutionTests(DestructionSetup):
    def test_execute_creates_records_and_hard_deletes_rows(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        destruction.execute_request(request, self.supervisor)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.EXECUTED)
        self.assertEqual(request.executor, self.supervisor)
        self.assertEqual(request.method, "hard_delete_db_and_media")
        records = DestructionRecord.objects.filter(request=request)
        self.assertEqual(records.count(), 7)
        record = records.filter(kind="finding").get()
        self.assertEqual(record.approver, self.head)
        self.assertEqual(record.executor, self.supervisor)
        self.assertEqual(record.requested_by, self.auditor)
        self.assertEqual(record.method, "hard_delete_db_and_media")
        self.assertTrue(record.object_ref)
        self.assertEqual(Finding.objects.count(), 0)
        self.assertEqual(Recommendation.objects.count(), 0)
        self.assertEqual(FollowupRound.objects.count(), 0)
        self.assertEqual(ManagementResponse.objects.count(), 0)
        self.assertEqual(ResponseAttachment.objects.count(), 0)
        self.assertEqual(Workpaper.objects.count(), 0)
        self.assertEqual(EvidenceFile.objects.count(), 0)
        # المهمة نفسها تبقى (الإتلاف لبنودها لا للمهمة)
        self.assertTrue(Engagement.objects.filter(pk=request.engagement_id).exists())

    def test_execute_deletes_physical_files(self):
        engagement = self.make_old_completed_engagement()
        evidence_path = EvidenceFile.objects.filter(workpaper__procedure__work_program__engagement=engagement).first().file.path
        attachment_path = ResponseAttachment.objects.filter(response__finding__engagement=engagement).first().file.path
        request = destruction.create_batch_request(engagement, self.auditor)
        destruction.approve_request(request, self.head)
        with self.captureOnCommitCallbacks(execute=True):
            destruction.execute_request(request, self.supervisor)
        import os

        self.assertFalse(os.path.exists(evidence_path))
        self.assertFalse(os.path.exists(attachment_path))

    def test_requestor_cannot_execute_own_request(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        with self.assertRaises(Exception):
            destruction.execute_request(request, self.auditor)

    def test_approver_cannot_execute_own_approval(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        with self.assertRaises(Exception):
            destruction.execute_request(request, self.head)

    def test_execute_requires_approved_status(self):
        request = self.make_request()
        with self.assertRaises(Exception):
            destruction.execute_request(request, self.supervisor)

    def test_execute_is_one_time(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        destruction.execute_request(request, self.supervisor)
        with self.assertRaises(Exception):
            destruction.execute_request(request, self.supervisor)

    def test_execute_rolls_back_on_failure(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        with mock.patch.object(destruction, "_delete_item_rows", side_effect=RuntimeError("boom")):
            with self.assertRaises(Exception):
                destruction.execute_request(request, self.supervisor)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.APPROVED)
        self.assertEqual(Finding.objects.count(), 1)
        self.assertEqual(DestructionRecord.objects.count(), 0)


class AppendOnlyRecordTests(DestructionSetup):
    def _make_record(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        destruction.execute_request(request, self.supervisor)
        return DestructionRecord.objects.first()

    def test_record_cannot_be_updated(self):
        record = self._make_record()
        record.kind = "tampered"
        with self.assertRaises(Exception):
            record.save()

    def test_record_cannot_be_deleted(self):
        record = self._make_record()
        with self.assertRaises(Exception):
            record.delete()


class DestructionScreenTests(DestructionSetup):
    def test_requests_list_permissions_and_languages(self):
        _login(self.client, self.auditor)
        self.assertEqual(self.client.get(reverse("retention:requests")).status_code, 200)
        with translation_override("en"):
            self.assertEqual(self.client.get(reverse("retention:requests")).status_code, 200)
        _login(self.client, self.sysadmin)
        self.assertEqual(self.client.get(reverse("retention:requests")).status_code, 403)
        _login(self.client, self.viewer)
        self.assertEqual(self.client.get(reverse("retention:requests")).status_code, 403)
        self.client.logout()
        response = self.client.get(reverse("retention:requests"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("accounts:login")))

    def test_records_list_shows_entries_after_execution(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        destruction.execute_request(request, self.supervisor)
        _login(self.client, self.auditor)
        response = self.client.get(reverse("retention:records"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, request.engagement_number)
        self.assertContains(response, "hard_delete_db_and_media")

    def test_register_page_shows_batch_request_button(self):
        engagement = self.make_old_completed_engagement()
        _login(self.client, self.head)
        response = self.client.get(reverse("retention:register"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("retention:request_create", args=[engagement.engagement_number]))

    def test_requests_list_shows_action_buttons_by_role(self):
        request = self.make_request()
        approve_url = reverse("retention:request_approve", args=[request.pk])
        execute_url = reverse("retention:request_execute", args=[request.pk])

        _login(self.client, self.supervisor)
        response = self.client.get(reverse("retention:requests"))
        self.assertNotContains(response, approve_url)  # بلا صلاحية الاعتماد
        self.assertNotContains(response, execute_url)  # التنفيذ متاح فقط بعد الاعتماد

        _login(self.client, self.head)
        response = self.client.get(reverse("retention:requests"))
        self.assertContains(response, approve_url)
        self.assertNotContains(response, execute_url)  # التنفيذ متاح فقط بعد الاعتماد

        # بعد الاعتماد: يختفي زر الاعتماد ويظهر زر التنفيذ لغير الطالب والمعتمد
        destruction.approve_request(request, self.head)
        _login(self.client, self.supervisor)
        response = self.client.get(reverse("retention:requests"))
        self.assertNotContains(response, approve_url)
        self.assertContains(response, execute_url)

    def test_workflow_end_to_end_via_views(self):
        engagement = self.make_old_completed_engagement()
        _login(self.client, self.auditor)
        response = self.client.post(reverse("retention:request_create", args=[engagement.engagement_number]))
        self.assertEqual(response.status_code, 302)
        request_obj = DestructionRequest.objects.get(engagement_number=engagement.engagement_number)

        _login(self.client, self.head)
        self.client.post(reverse("retention:request_approve", args=[request_obj.pk]))
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, DestructionRequest.Status.APPROVED)

        _login(self.client, self.supervisor)
        response = self.client.post(reverse("retention:request_execute", args=[request_obj.pk]))
        self.assertEqual(response.status_code, 302)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, DestructionRequest.Status.EXECUTED)
        self.assertEqual(DestructionRecord.objects.filter(request=request_obj).count(), 7)
