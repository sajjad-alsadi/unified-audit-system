"""ع-01 (الملاحظات والردود): فشل كتابة حدث التدقيق يتراجع عن التغيير كاملاً (PRD B7/D4).

كل معالج يحفظ التغيير ويكتب حدثه داخل معاملة واحدة، فإن فشل record() لم يبقَ تغيير بلا أثر.
والتنبيهات (التي ترسل بريداً) تُسجَّل بعد التثبيت فلا تخرج على تغيير متراجَع عنه.
"""
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record as real_record
from apps.findings.models import (
    Finding,
    FollowupRound,
    Impact,
    Likelihood,
    Recommendation,
    RiskCategory,
    Source,
    Status,
)
from apps.notifications.models import Notification
from apps.responses.models import ManagementResponse, ResponseAttachment
from tests.base import BaseUserTestCase
from tests.test_responses_views import ResponseCycleFixtureMixin, _login

AUDIT_FAILURE = "audit service unavailable"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 32


def _fail_on(target_event):
    def side_effect(event_code, *args, **kwargs):
        if event_code == target_event:
            raise RuntimeError(AUDIT_FAILURE)
        return real_record(event_code, *args, **kwargs)

    return side_effect


class AtomicitySetup(ResponseCycleFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self._setup_cycle()

    def _finding_data(self, **extra):
        data = {
            "title_ar": "ضعف ضوابط تسوية الحسابات",
            "finding_type": "design_deficiency",
            "likelihood": Likelihood.LIKELY,
            "impact": Impact.HIGH,
            "source": Source.INTERNAL_AUDIT,
            "risk_category": RiskCategory.INFOSEC,
            "cause": "غياب إجراء موثق للتسوية.",
            "root_cause_category": self.root_cause.pk,
            "effect": "فروقات غير مكتشفة.",
            "statement": "لا توجد تسوية شهرية موثقة.",
            "recommendation_summary": "توثيق التسوية الشهرية.",
        }
        data.update(extra)
        return data

    def _draft(self, submitted=False):
        finding = Finding.objects.create(
            engagement=self.engagement,
            title_ar="مسودة اختبار الذرية",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="سبب اختبار.",
            root_cause_category=self.root_cause,
            effect="أثر اختبار.",
            statement="نص اختبار.",
            recommendation_summary="توصية مختصرة.",
            prepared_by=self.auditor,
        )
        Recommendation.objects.create(finding=finding, title_ar="توصية", text_ar="نص التوصية.")
        if submitted:
            finding.submitted_at = timezone.now()
            finding.submitted_by = self.auditor
            finding.save()
        return finding

    def _approved(self):
        finding = self._draft(submitted=True)
        finding.status = Status.APPROVED
        finding.approved_by = self.supervisor
        finding.save()
        return finding

    def _post_failing(self, module, event_code, url, data=None):
        with patch(f"apps.{module}.views.record", side_effect=_fail_on(event_code)):
            with self.assertRaises(RuntimeError):
                self.client.post(url, data or {})
        self.assertFalse(AuditEvent.objects.filter(event_code=event_code).exists())


class FindingsAtomicityTests(AtomicitySetup):
    def test_create_rolls_back_when_audit_fails(self):
        _login(self.client, "auditor1")
        before = Finding.objects.count()
        self._post_failing(
            "findings",
            "finding_created",
            reverse("findings:finding_create", args=[self.engagement.pk]),
            self._finding_data(),
        )
        self.assertEqual(Finding.objects.count(), before)

    def test_edit_rolls_back_when_audit_fails(self):
        finding = self._draft()
        _login(self.client, "auditor1")
        self._post_failing(
            "findings",
            "finding_updated",
            reverse("findings:finding_edit", args=[finding.pk]),
            self._finding_data(title_ar="عنوان معدّل لا يُحفظ"),
        )
        finding.refresh_from_db()
        self.assertEqual(finding.title_ar, "مسودة اختبار الذرية")

    def test_submit_rolls_back_when_audit_fails(self):
        finding = self._draft()
        _login(self.client, "auditor1")
        self._post_failing("findings", "finding_submitted", reverse("findings:finding_submit", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertIsNone(finding.submitted_at)
        self.assertIsNone(finding.submitted_by)

    def test_approve_rolls_back_and_sends_no_alert_when_audit_fails(self):
        finding = self._draft(submitted=True)
        _login(self.client, "planner")
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            self._post_failing("findings", "finding_approved", reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.DRAFT)
        self.assertIsNone(finding.approved_by)
        self.assertEqual(callbacks, [])

    def test_send_to_auditee_rolls_back_and_notifies_nobody_when_audit_fails(self):
        finding = self._approved()
        _login(self.client, "planner")
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            self._post_failing(
                "findings",
                "finding_sent_to_auditee",
                reverse("findings:finding_send_to_auditee", args=[finding.pk]),
            )
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.APPROVED)
        self.assertIsNone(finding.sent_to_auditee_at)
        self.assertEqual(callbacks, [])
        self.assertFalse(Notification.objects.exists())

    def test_send_to_auditee_notifies_only_after_commit(self):
        finding = self._approved()
        _login(self.client, "planner")
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.client.post(reverse("findings:finding_send_to_auditee", args=[finding.pk]))
        self.assertFalse(Notification.objects.exists())
        self.assertEqual(len(callbacks), 1)
        callbacks[0]()
        self.assertTrue(Notification.objects.filter(recipient=self.auditee).exists())

    def test_recommendation_create_rolls_back_when_audit_fails(self):
        finding = self._draft()
        _login(self.client, "auditor1")
        self._post_failing(
            "findings",
            "recommendation_created",
            reverse("findings:recommendation_create", args=[finding.pk]),
            {"title_ar": "توصية ثانية", "text_ar": "نص التوصية الثانية."},
        )
        self.assertEqual(finding.recommendations.count(), 1)

    def test_tolerance_rolls_back_when_audit_fails(self):
        # م-16: قرار تجاوز حد التحمّل قبل الإرسال الرسمي فقط، فيُختبر على مسودة لا على ملاحظة مرسلة.
        finding = self._draft()
        _login(self.client, "chief")
        self._post_failing(
            "findings",
            "finding_tolerance_breach_changed",
            reverse("findings:finding_tolerance", args=[finding.pk]),
            {"tolerance_breach": "on", "reason": "تجاوز حد التحمل"},
        )
        finding.refresh_from_db()
        self.assertFalse(finding.tolerance_breach)
        self.assertFalse(Notification.objects.exists())

    def test_extend_deadline_rolls_back_when_audit_fails(self):
        old_deadline = self.finding.response_deadline
        _login(self.client, "planner")
        self._post_failing(
            "findings",
            "response_deadline_extended",
            reverse("findings:finding_extend_deadline", args=[self.finding.pk]),
            {"deadline_days": 10, "reason": "طلب الجهة مهلة إضافية"},
        )
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.response_deadline, old_deadline)

    def test_followup_round_create_rolls_back_when_audit_fails(self):
        recommendation = self.finding.recommendations.get()
        _login(self.client, "auditor1")
        self._post_failing(
            "findings",
            "followup_round_created",
            reverse("findings:followup_round_create", args=[recommendation.pk]),
            {"status": "in_progress", "progress_notes": "بدء المعالجة"},
        )
        self.assertFalse(FollowupRound.objects.exists())


class ResponsesAtomicityTests(AtomicitySetup):
    def _submitted(self):
        self._await()
        self._submit_response()
        return ManagementResponse.objects.get(finding=self.finding)

    def test_response_submit_rolls_back_when_audit_fails(self):
        self._await()
        _login(self.client, "auditee1")
        self._post_failing(
            "responses",
            "response_submitted",
            reverse("responses:response_create", args=[self.finding.pk]),
            self._respond_data(),
        )
        self.assertFalse(ManagementResponse.objects.exists())
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)

    def test_response_review_rolls_back_when_audit_fails(self):
        response_obj = self._submitted()
        _login(self.client, "planner")
        self._post_failing(
            "responses",
            "response_accepted",
            reverse("responses:response_review", args=[response_obj.pk]),
            {"decision": "accepted", "comment": "الخطة مقبولة."},
        )
        response_obj.refresh_from_db()
        self.finding.refresh_from_db()
        self.assertIsNone(response_obj.review_decision)
        self.assertIsNone(response_obj.reviewed_by)
        self.assertEqual(self.finding.status, Status.RESPONDED)

    def test_response_cancel_rolls_back_when_audit_fails(self):
        response_obj = self._submitted()
        _login(self.client, "auditee1")
        self._post_failing(
            "responses",
            "response_deleted",
            reverse("responses:response_cancel", args=[response_obj.pk]),
        )
        response_obj.refresh_from_db()
        self.finding.refresh_from_db()
        self.assertFalse(response_obj.is_deleted)
        self.assertEqual(self.finding.status, Status.RESPONDED)

    def test_attachment_upload_rolls_back_and_removes_stored_file_when_audit_fails(self):
        response_obj = self._submitted()
        _login(self.client, "auditee1")
        stored = []

        from django.db.models.fields.files import FieldFile

        real_save = FieldFile.save

        def tracking_save(field_file, name, content, save=True):
            real_save(field_file, name, content, save=save)
            stored.append((field_file.storage, field_file.name))

        with patch.object(FieldFile, "save", tracking_save):
            self._post_failing(
                "responses",
                "response_attachment_uploaded",
                reverse("responses:attachment_upload", args=[response_obj.pk]),
                {"file": SimpleUploadedFile("evidence.png", PNG_BYTES, content_type="image/png"), "pan_attestation": "on"},
            )
        self.assertFalse(ResponseAttachment.objects.exists())
        self.assertEqual(len(stored), 1)
        storage, name = stored[0]
        self.assertFalse(storage.exists(name))

    def test_attachment_delete_rolls_back_when_audit_fails(self):
        response_obj = self._submitted()
        _login(self.client, "auditee1")
        self.client.post(
            reverse("responses:attachment_upload", args=[response_obj.pk]),
            {"file": SimpleUploadedFile("evidence.png", PNG_BYTES, content_type="image/png"), "pan_attestation": "on"},
        )
        attachment = ResponseAttachment.objects.get(response=response_obj)
        self._post_failing(
            "responses",
            "response_attachment_deleted",
            reverse("responses:attachment_delete", args=[attachment.pk]),
        )
        attachment.refresh_from_db()
        self.assertFalse(attachment.is_deleted)
        attachment.file.storage.delete(attachment.file.name)
