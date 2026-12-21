"""إصلاحات المراجعة (الجولة الباقية) — محور dataops.

ن-38: فشل حذف ملفات الإتلاف يُسجَّل ولا يُبتلع، وأحداث الإتلاف تحمل عنوان IP (PRD D4).
"""

from unittest import mock

from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.retention import destruction
from apps.retention.models import DestructionRequest

from tests.test_retention_destruction import DestructionSetup, _login


class FileRemovalAndIpTests(DestructionSetup):
    """ن-38: فشل حذف الملف يُسجَّل ولا يُبتلع، وأحداث الإتلاف تحمل IP."""

    def test_file_removal_failure_is_logged_and_audited(self):
        request = self.make_request()
        destruction.approve_request(request, self.head)
        with mock.patch("os.remove", side_effect=OSError("disk busy")):
            with self.assertLogs("apps.retention.destruction", level="ERROR"):
                with self.captureOnCommitCallbacks(execute=True):
                    destruction.execute_request(request, self.supervisor, ip="10.0.0.9")
        failure = AuditEvent.objects.filter(
            event_code="destruction.execute", result=AuditEvent.RESULT_FAILED
        ).get()
        self.assertEqual(failure.detail.get("files_not_removed"), 2)
        self.assertEqual(failure.ip_address, "10.0.0.9")

    def test_destruction_events_carry_ip_from_views(self):
        engagement = self.make_old_completed_engagement()
        _login(self.client, self.auditor)
        self.client.post(
            reverse("retention:request_create", args=[engagement.engagement_number]),
            REMOTE_ADDR="10.1.2.3",
        )
        event = AuditEvent.objects.filter(event_code="destruction.request").get()
        self.assertEqual(event.ip_address, "10.1.2.3")
        request_obj = DestructionRequest.objects.get(engagement=engagement)
        _login(self.client, self.head)
        self.client.post(reverse("retention:request_approve", args=[request_obj.pk]), REMOTE_ADDR="10.1.2.4")
        self.assertEqual(AuditEvent.objects.get(event_code="destruction.approve").ip_address, "10.1.2.4")
        _login(self.client, self.supervisor)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("retention:request_execute", args=[request_obj.pk]), REMOTE_ADDR="10.1.2.5")
        self.assertEqual(
            AuditEvent.objects.get(event_code="destruction.execute", result=AuditEvent.RESULT_SUCCESS).ip_address,
            "10.1.2.5",
        )

    def test_reject_event_carries_ip(self):
        request = self.make_request()
        _login(self.client, self.head)
        self.client.post(
            reverse("retention:request_reject", args=[request.pk]),
            {"rejection_reason": "يُحتفظ بها لطلب جهة رقابية"},
            REMOTE_ADDR="10.1.2.6",
        )
        self.assertEqual(AuditEvent.objects.get(event_code="destruction.reject").ip_address, "10.1.2.6")
