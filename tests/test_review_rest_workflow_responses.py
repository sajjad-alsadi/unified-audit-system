"""اختبارات إصلاحات جولة الملاحظات المتبقية لمحور ردود الإدارة (responses)."""

from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.findings.models import Finding, Status
from apps.responses.models import ManagementResponse, ResponseAttachment

from tests.base import make_user
from tests.test_responses_views import ResponseCycleSetup
from tests.test_responses_views import _login


class ClarificationDeadlineTests(ResponseCycleSetup):
    """م-15: طلب الاستيضاح يضبط مهلة رد جديدة بدل المهلة المنقضية."""

    def test_clarification_sets_fresh_deadline(self):
        self._await()
        self._submit_response()
        Finding.objects.filter(pk=self.finding.pk).update(response_deadline=timezone.now() - timedelta(days=1))
        response = ManagementResponse.objects.get(finding=self.finding)
        _login(self.client, "planner")
        self.client.post(
            reverse("responses:response_review", args=[response.pk]),
            {"decision": "clarification_requested", "comment": "يرجى توضيح الجدول الزمني."},
        )
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)
        self.assertGreater(self.finding.response_deadline, timezone.now() + timedelta(days=1))
        event = self.assertInAuditLog("response_clarification_requested", username="planner")
        self.assertIn("new_deadline", event.detail)


PAN = "4111 1111 1111 1111"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"0" * 32


class PanAndAttestationTests(ResponseCycleSetup):
    """م-17: نص الرد يُفحص بحثاً عن أرقام البطاقات، ورفع مرفق الرد يتطلب الإقرار."""

    def test_response_with_pan_in_plan_rejected(self):
        self._await()
        self._submit_response(processing_plan=f"سنراجع البطاقة {PAN} خلال الربع.")
        self.assertFalse(ManagementResponse.objects.filter(finding=self.finding).exists())

    def test_attachment_upload_requires_attestation(self):
        self._await()
        self._submit_response()
        response = ManagementResponse.objects.get(finding=self.finding)
        _login(self.client, "auditee1")
        self.client.post(
            reverse("responses:attachment_upload", args=[response.pk]),
            {"file": SimpleUploadedFile("evidence.png", PNG_BYTES, content_type="image/png")},
        )
        self.assertFalse(ResponseAttachment.objects.exists())
        self.client.post(
            reverse("responses:attachment_upload", args=[response.pk]),
            {"file": SimpleUploadedFile("evidence.png", PNG_BYTES, content_type="image/png"), "pan_attestation": "on"},
        )
        self.assertTrue(ResponseAttachment.objects.exists())


class AttachmentOwnershipTests(ResponseCycleSetup):
    """ن-20: مرفقات الرد يديرها مقدّمه وحده، وقبل انقضاء المهلة."""

    def _response_with_attachment(self):
        self._await()
        self._submit_response()
        response = ManagementResponse.objects.get(finding=self.finding)
        _login(self.client, "auditee1")
        self.client.post(
            reverse("responses:attachment_upload", args=[response.pk]),
            {"file": SimpleUploadedFile("evidence.png", PNG_BYTES, content_type="image/png"), "pan_attestation": "on"},
        )
        return response, ResponseAttachment.objects.get(response=response)

    def _colleague(self):
        colleague = make_user("auditee_colleague", "auditee")
        colleague.entity = self.auditee.entity
        colleague.save(update_fields=["entity"])
        return colleague

    def test_colleague_cannot_upload_or_archive(self):
        response, attachment = self._response_with_attachment()
        self._colleague()
        _login(self.client, "auditee_colleague")
        upload = self.client.post(
            reverse("responses:attachment_upload", args=[response.pk]),
            {"file": SimpleUploadedFile("other.png", PNG_BYTES, content_type="image/png"), "pan_attestation": "on"},
        )
        self.assertEqual(upload.status_code, 403)
        delete = self.client.post(reverse("responses:attachment_delete", args=[attachment.pk]))
        self.assertEqual(delete.status_code, 403)
        attachment.refresh_from_db()
        self.assertFalse(attachment.is_deleted)
        self.assertEqual(ResponseAttachment.objects.count(), 1)

    def test_no_attachment_changes_after_deadline(self):
        response, attachment = self._response_with_attachment()
        Finding.objects.filter(pk=self.finding.pk).update(response_deadline=timezone.now() - timedelta(minutes=1))
        _login(self.client, "auditee1")
        self.client.post(
            reverse("responses:attachment_upload", args=[response.pk]),
            {"file": SimpleUploadedFile("late.png", PNG_BYTES, content_type="image/png"), "pan_attestation": "on"},
        )
        self.client.post(reverse("responses:attachment_delete", args=[attachment.pk]))
        attachment.refresh_from_db()
        self.assertFalse(attachment.is_deleted)
        self.assertEqual(ResponseAttachment.objects.count(), 1)


class AuditeeVisibilityTests(ResponseCycleSetup):
    """ن-21: ملاحظة تظهر في «ملاحظاتي» تُفتح للاطلاع ولو أُغلقت المهمة، دون أفعال رد."""

    def test_detail_viewable_after_engagement_completed(self):
        from apps.engagements.models import Engagement

        Engagement.objects.filter(pk=self.engagement.pk).update(status="completed")
        _login(self.client, "auditee1")
        listing = self.client.get(reverse("responses:my_findings"))
        self.assertContains(listing, self.finding.finding_number)
        response = self.client.get(reverse("responses:auditee_finding_detail", args=[self.finding.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_open_window"])
        self.assertFalse(response.context["can_respond"])
