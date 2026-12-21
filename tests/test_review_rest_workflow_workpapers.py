"""اختبارات إصلاحات جولة الملاحظات المتبقية لمحور أوراق العمل (workpapers)."""

from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement, EngagementStatus
from apps.workpapers.models import EvidenceFile, Status, Workpaper

from tests import test_workpapers_evidence_views as base_module
from tests.test_workpapers_evidence_views import _login


class RestWorkpaperTests(base_module.EvidenceViewTests):
    """يرث إعداد اختبارات الأدلة دون إعادة تشغيل اختباراتها."""

    def _submit(self):
        _login(self.client, "auditor1")
        self.client.post(reverse("workpapers:workpaper_submit", args=[self.workpaper.pk]))
        self.workpaper.refresh_from_db()
        self.assertEqual(self.workpaper.status, Status.SUBMITTED_FOR_REVIEW)

    def test_no_evidence_changes_while_submitted(self):
        """م-25: لا رفع ولا سحب للأدلة أثناء «مقدّمة للمراجعة»."""
        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        self._submit()
        self._upload("pdf.pdf")
        self.assertEqual(EvidenceFile.objects.filter(workpaper=self.workpaper).count(), 1)
        _login(self.client, "auditor1")
        self.client.post(self._withdraw_url(evidence))
        evidence.refresh_from_db()
        self.assertFalse(evidence.is_deleted)

    def test_review_event_lists_reviewed_evidence(self):
        """م-25: حدث المراجعة يثبت قائمة الأدلة المعتمدة ببصماتها."""
        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        self._submit()
        _login(self.client, "planner")
        self.client.post(reverse("workpapers:workpaper_review", args=[self.workpaper.pk]), {"review_notes": "مراجعة"})
        event = AuditEvent.objects.get(event_code="workpaper_reviewed")
        self.assertEqual(event.detail.get("evidence"), [{"id": str(evidence.id), "sha256": evidence.sha256}])

    def test_no_transitions_after_engagement_closed(self):
        """م-26: لا تقديم ولا مراجعة ولا أرشفة في مهمة مغلقة."""
        self._submit()
        Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.COMPLETED)
        _login(self.client, "planner")
        self.client.post(reverse("workpapers:workpaper_review", args=[self.workpaper.pk]), {"review_notes": "مراجعة"})
        self.client.post(reverse("workpapers:workpaper_return", args=[self.workpaper.pk]), {"return_reason": "نقص"})
        self.workpaper.refresh_from_db()
        self.assertEqual(self.workpaper.status, Status.SUBMITTED_FOR_REVIEW)
        self.assertFalse(AuditEvent.objects.filter(event_code__in=["workpaper_reviewed", "workpaper_returned"]).exists())

    def test_dates_reset_on_each_cycle(self):
        """ن-39: بعد الإرجاع تُسجَّل تواريخ التقديم والمراجعة للدورة الجديدة."""
        self._submit()
        first_submitted = self.workpaper.submitted_at
        _login(self.client, "planner")
        self.client.post(reverse("workpapers:workpaper_review", args=[self.workpaper.pk]), {"review_notes": "مراجعة"})
        self.client.post(reverse("workpapers:workpaper_return", args=[self.workpaper.pk]), {"return_reason": "نقص"})
        self.workpaper.refresh_from_db()
        self.assertEqual(self.workpaper.status, Status.RETURNED_FOR_REVISION)
        self.assertIsNone(self.workpaper.reviewed_at)
        self.assertIsNone(self.workpaper.reviewed_by)
        _login(self.client, "auditor1")
        self.client.post(reverse("workpapers:workpaper_resume", args=[self.workpaper.pk]))
        self.client.post(reverse("workpapers:workpaper_submit", args=[self.workpaper.pk]))
        self.workpaper.refresh_from_db()
        self.assertEqual(self.workpaper.status, Status.SUBMITTED_FOR_REVIEW)
        self.assertGreater(self.workpaper.submitted_at, first_submitted)


    def test_download_ignores_client_content_type(self):
        """ن-40: نوع المحتوى عند التنزيل من الامتداد لا مما أرسله المتصفح."""
        self._upload("txt.txt")
        evidence = EvidenceFile.objects.get(workpaper=self.workpaper)
        EvidenceFile.objects.filter(pk=evidence.pk).update(content_type="text/html")
        _login(self.client, "auditor1")
        response = self.client.get(self._download_url(evidence))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/plain"))


for _name in [name for name in vars(base_module.EvidenceViewTests) if name.startswith("test_")]:
    if _name not in vars(RestWorkpaperTests):
        setattr(RestWorkpaperTests, _name, None)
