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

