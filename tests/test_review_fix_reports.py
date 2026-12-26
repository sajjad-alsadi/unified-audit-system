"""إصلاحات المراجعة في دورة التقرير الدوري: فصل المهام (ع-02) وكتابة حدث التدقيق داخل معاملة التغيير (ع-01)."""
from unittest import skipUnless
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.reports import pdf as pdf_service
from apps.reports.models import LEGACY_TEMPLATE, PeriodicReport, ReportState, ReportType
from tests import test_reports as reports_tests
from tests.base import REPORT_DETAILS, make_user

AUDIT_DOWN = RuntimeError("audit service unavailable")


_login_client = reports_tests._login_client


class ReportFixBase(reports_tests.ReportsBase):
    def _report(self, created_by, state=ReportState.DRAFT, report_type=ReportType.QUARTERLY, number=1):
        report = PeriodicReport.objects.create(
            report_type=report_type,
            period_year=2026,
            period_quarter="q1" if report_type == ReportType.QUARTERLY else "",
            report_number=number,
            created_by=created_by,
            **REPORT_DETAILS,
        )
        if state != ReportState.DRAFT:
            PeriodicReport.objects.filter(pk=report.pk).update(state=state)
            report.refresh_from_db()
        return report


class ReportCycleSegregationTests(ReportFixBase):
    """ع-02: المراجع ≠ المُعِدّ، والمعتمد ≠ المُعِدّ وغير المراجع — على الخادم."""

    def test_preparer_cannot_review_own_report_after_submitting(self):
        # ن-11: التقديم للمُعِدّ، والمراجعة خطوة مستقلة لا يؤديها المُعِدّ.
        make_user("rep_deputy", "head", head_title="deputy")  # معتمد مستقل، فلا يُرفض قبل القاعدة المختبرة
        report = self._report(created_by=self.head)
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
        response = self.client.post(reverse("reports:report_review", args=[report.pk]))
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        self.assertIsNone(report.reviewed_by)
        self.assertFalse(AuditEvent.objects.filter(event_code="report_reviewed").exists())

    def test_reviewer_cannot_approve_report_they_reviewed(self):
        make_user("rep_deputy", "head", head_title="deputy")  # معتمد مستقل، فلا يُرفض قبل القاعدة المختبرة
        report = self._report(created_by=self.auditor)
        _login_client(self.client, "rep_aud")
        self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_review", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        self.assertEqual(report.reviewed_by, self.head)
        response = self.client.post(reverse("reports:report_approve", args=[report.pk]))
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        self.assertIsNone(report.approved_by)
        self.assertFalse(AuditEvent.objects.filter(event_code="report_approved").exists())

    def test_preparer_cannot_approve_own_report(self):
        make_user("rep_deputy", "head", head_title="deputy")  # معتمد مستقل، فلا يُرفض قبل القاعدة المختبرة
        report = self._report(created_by=self.head)
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
        _login_client(self.client, "rep_sup")
        self.client.post(reverse("reports:report_review", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_approve", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        self.assertIsNone(report.approved_by)
        self.assertFalse(AuditEvent.objects.filter(event_code="report_approved").exists())

    def test_distinct_preparer_reviewer_and_approver_succeed(self):
        report = self._report(created_by=self.auditor)
        _login_client(self.client, "rep_aud")
        self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
        _login_client(self.client, "rep_sup")
        self.client.post(reverse("reports:report_review", args=[report.pk]))
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_approve", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.APPROVED)
        self.assertEqual(
            (report.created_by, report.reviewed_by, report.approved_by),
            (self.auditor, self.supervisor, self.head),
        )
        self.assertTrue(AuditEvent.objects.filter(event_code="report_approved", object_id=str(report.pk)).exists())

    def test_model_save_rejects_self_review_and_self_approval(self):
        report = self._report(created_by=self.head)
        report.state, report.submitted_by = ReportState.UNDER_REVIEW, self.auditor
        report.reviewed_by = self.head
        with self.assertRaises(ValidationError):
            report.save()
        report = self._report(created_by=self.auditor, number=2)
        report.state, report.submitted_by = ReportState.UNDER_REVIEW, self.auditor
        report.reviewed_by = self.supervisor
        report.save()
        report.state = ReportState.APPROVED
        report.approved_by = self.supervisor
        with self.assertRaises(ValidationError):
            report.save()
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        report.approved_by = self.head
        report.state = ReportState.APPROVED
        report.save()
        self.assertEqual(report.state, ReportState.APPROVED)

    def test_clean_rejects_segregation_breach(self):
        report = self._report(created_by=self.head)
        report.approved_by = self.head
        with self.assertRaises(ValidationError):
            report.clean()

    def test_legacy_single_user_report_can_still_move_forward(self):
        # سجلات سبقت القيد: لا يُفرض فصل المهام بأثر رجعي على انتقالات لا تمسّ المراجعة أو الاعتماد.
        report = self._report(created_by=self.head, state=ReportState.APPROVED)
        PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=self.head, approved_by=self.head)
        report.refresh_from_db()
        report.state = ReportState.ISSUED
        report.save()
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.ISSUED)


class ReportCycleAtomicityTests(ReportFixBase):
    """ع-01: فشل كتابة الحدث يتراجع عن انتقال حالة التقرير."""

    def test_submit_review_rolls_back_when_audit_fails(self):
        report = self._report(created_by=self.auditor)
        _login_client(self.client, "rep_aud")
        with patch("apps.reports.views.record", side_effect=AUDIT_DOWN):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.DRAFT)
        self.assertIsNone(report.reviewed_by)

    def test_return_draft_rolls_back_when_audit_fails(self):
        report = self._report(created_by=self.auditor, state=ReportState.UNDER_REVIEW)
        _login_client(self.client, "rep_sup")
        with patch("apps.reports.views.record", side_effect=AUDIT_DOWN):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("reports:report_return_draft", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)

    def test_approve_rolls_back_when_audit_fails(self):
        report = self._report(created_by=self.auditor)
        PeriodicReport.objects.filter(pk=report.pk).update(state=ReportState.UNDER_REVIEW, reviewed_by=self.supervisor)
        _login_client(self.client, "rep_head")
        with patch("apps.reports.views.record", side_effect=AUDIT_DOWN):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("reports:report_approve", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        self.assertIsNone(report.approved_by)
        self.assertFalse(AuditEvent.objects.filter(event_code="report_approved").exists())

    @skipUnless(pdf_service.weasyprint_available(), "WeasyPrint (pango) unavailable")
    def test_issue_rolls_back_and_removes_version_file_when_audit_fails(self):
        # م-43: الإصدار مقصور على الأنواع التي لها قالب PDF رسمي.
        report = PeriodicReport(
            report_type=ReportType.ENGAGEMENT_RESULTS, engagement=self.engagement, period_year=2026, report_number=90,
            state=ReportState.APPROVED, created_by=self.auditor, approved_by=self.head, template_family=LEGACY_TEMPLATE, **REPORT_DETAILS,
        )
        PeriodicReport.objects.bulk_create([report])  # معتمد قبل الترقية بلا لقطة
        _login_client(self.client, "rep_head")
        saved = []
        real_generate = pdf_service.generate_report_version

        def tracking_generate(*args, **kwargs):
            version = real_generate(*args, **kwargs)
            saved.append((version.file.storage, version.file.name))
            return version

        with patch("apps.reports.views.pdf_service.generate_report_version", side_effect=tracking_generate):
            with patch("apps.reports.views.record", side_effect=AUDIT_DOWN):
                with self.assertRaises(RuntimeError):
                    self.client.post(reverse("reports:report_issue", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.APPROVED)
        self.assertIsNone(report.issued_at)
        self.assertEqual(report.versions.count(), 0)
        self.assertEqual(len(saved), 1)
        storage, name = saved[0]
        self.assertFalse(storage.exists(name))
