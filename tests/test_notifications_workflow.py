"""تنبيهات سير العمل المتبقية (tasks/plan-notifications-coverage.md §3 السطور 15 و16 و26 و27 و28).

15 تقديم ورقة عمل (مشرف المهمة) · 16 قرار مراجعتها (معدّها) · 26 اعتماد الملاحظة/إرجاعها (معدّها)
27 مراجعة رد الإدارة (عملاء التدقيق في جهة الملاحظة وحدها + معدّها) · 28 خطوات الإتلاف (المعتمِد ثم مقدِّم الطلب).
لا يُنبَّه المنفِّذ، وعزل جهة `auditee` مفروض: عميل جهة أخرى لا يصله شيء. الفشل في التنبيه يسحب الإجراء.
"""
from unittest import mock

from django.urls import reverse

from apps.findings.models import Status as FindingStatus
from apps.notifications.models import Event, Notification
from apps.responses.models import ManagementResponse
from apps.retention import destruction
from apps.retention.models import DestructionRequest
from apps.workpapers.models import Status as WorkpaperStatus
from apps.workpapers.models import Workpaper
from tests.base import BaseUserTestCase
from tests.test_findings_views import FindingFixtureMixin, _login as finding_login
from tests import test_responses_views as response_tests
from tests.test_retention_destruction import DestructionSetup
from tests import test_workpapers_views as workpaper_tests


def _reuse(cls):
    """يرث تركيبات صنف اختبار قائم دون إعادة تشغيل اختباراته الموروثة (اختباراتي المعرَّفة في الصنف نفسه تبقى)."""
    for base in cls.__bases__:
        for name in dir(base):
            if name.startswith("test") and name not in cls.__dict__:
                setattr(cls, name, None)
    return cls


def recipients(event):
    return sorted(n.recipient.username for n in Notification.objects.filter(event_code=event))


@_reuse
class WorkpaperNotificationTests(workpaper_tests.WorkpaperViewTests):
    def test_submit_notifies_the_lead_supervisor_not_the_preparer(self):
        workpaper = self._submitted_workpaper()
        self.assertEqual(workpaper.status, WorkpaperStatus.SUBMITTED_FOR_REVIEW)
        self.assertEqual(recipients(Event.WORKPAPER_SUBMITTED), ["planner"])
        note = Notification.objects.get(event_code=Event.WORKPAPER_SUBMITTED)
        self.assertEqual((note.target_type, note.target_id), ("workpaper", str(workpaper.pk)))

    def test_review_and_return_notify_the_preparer_only(self):
        workpaper = self._submitted_workpaper()
        workpaper_tests._login(self.client, "planner")
        self.client.post(reverse("workpapers:workpaper_review", args=[workpaper.pk]), {"review_notes": "سليمة"})
        self.assertEqual(recipients(Event.WORKPAPER_RETURNED), ["auditor1"])
        self.client.post(reverse("workpapers:workpaper_return", args=[workpaper.pk]), {"return_reason": "استكمال الأدلة"})
        self.assertEqual(Notification.objects.filter(event_code=Event.WORKPAPER_RETURNED).count(), 2, "قراران مميَّزان")

    def test_notification_failure_rolls_back_the_submit(self):
        self._create_workpaper()
        workpaper = Workpaper.objects.get()
        with mock.patch("apps.notifications.service.notify", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("workpapers:workpaper_submit", args=[workpaper.pk]))
        workpaper.refresh_from_db()
        self.assertEqual(workpaper.status, WorkpaperStatus.DRAFT)


class FindingDecisionNotificationTests(FindingFixtureMixin, BaseUserTestCase):
    def test_approve_and_return_notify_the_finding_author_only(self):
        finding = self._approved_finding()
        self.assertEqual(finding.status, FindingStatus.APPROVED)
        self.assertEqual(recipients(Event.FINDING_DECISION), ["auditor1"])
        finding_login(self.client, "planner")
        self.client.post(reverse("findings:finding_return", args=[finding.pk]), {"return_reason": "تحسين الصياغة"})
        finding.refresh_from_db()
        self.assertEqual(finding.status, FindingStatus.DRAFT)
        self.assertEqual(Notification.objects.filter(event_code=Event.FINDING_DECISION).count(), 2)


@_reuse
class ResponseDecisionNotificationTests(response_tests.ResponseReviewViewTests):
    def test_review_notifies_only_the_findings_own_entity_auditees_and_the_author(self):
        self._await()
        self._submit_response()
        response_obj = ManagementResponse.objects.get(finding=self.finding)
        self._review(response_obj, "accepted", comment="الخطة مقبولة.")
        self.assertEqual(recipients(Event.RESPONSE_DECISION), ["auditee1", "auditor1"])
        self.assertNotIn("auditee2", recipients(Event.RESPONSE_DECISION), "عزل جهة auditee")

    def test_review_failure_rolls_back_the_decision(self):
        self._await()
        self._submit_response()
        response_obj = ManagementResponse.objects.get(finding=self.finding)
        with mock.patch("apps.notifications.service.notify", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                self._review(response_obj, "accepted", comment="x")
        response_obj.refresh_from_db()
        self.assertIsNone(response_obj.review_decision)


@_reuse
class DestructionNotificationTests(DestructionSetup):
    def test_request_notifies_the_approvers_then_decisions_notify_the_requester(self):
        request = self.make_request()
        self.assertEqual(recipients(Event.DESTRUCTION_STEP), ["chief"], "المعتمِد المختص لا الطالب")
        destruction.approve_request(request, self.head)
        self.assertEqual(sorted(n.recipient.username for n in Notification.objects.filter(event_code=Event.DESTRUCTION_STEP)), ["auditor1", "chief"])
        note = Notification.objects.filter(event_code=Event.DESTRUCTION_STEP, recipient=self.auditor).get()
        self.assertEqual((note.target_type, note.target_id), ("destruction", str(request.pk)))

    def test_rejection_notifies_the_requester(self):
        request = self.make_request()
        destruction.reject_request(request, self.head, "بعد مراجعة لجنة الاحتفاظ")
        self.assertEqual(Notification.objects.filter(event_code=Event.DESTRUCTION_STEP, recipient=self.auditor).count(), 1)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.REJECTED)

    def test_approval_rolls_back_when_the_notification_fails(self):
        request = self.make_request()
        with mock.patch("apps.retention.destruction.notify_destruction_step", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                destruction.approve_request(request, self.head)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.REQUESTED)
