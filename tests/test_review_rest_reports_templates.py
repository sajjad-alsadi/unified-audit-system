"""م-43: لا يُصدر نوع تقرير لا قالب PDF رسمياً له (بدل طباعته بقالب «نتائج تدقيق الأعمال»)."""
from unittest.mock import patch

from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.reports.models import LEGACY_TEMPLATE, PeriodicReport, ReportState, ReportType
from apps.reports import pdf as pdf_service
from tests.base import REPORT_DETAILS
from tests.test_review_fix_reports import ReportFixBase, _login_client
from tests.test_review_rest_reports_freeze import MINIMAL_PDF


class PdfTemplatePerTypeTests(ReportFixBase):
    def setUp(self):
        super().setUp()
        self.rendered = []

        def fake_html_to_pdf(html):
            self.rendered.append(html)
            return MINIMAL_PDF

        patcher = patch("apps.reports.pdf.html_to_pdf", side_effect=fake_html_to_pdf)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_only_types_with_a_template_are_supported(self):
        self.assertTrue(pdf_service.has_pdf_template(ReportType.ENGAGEMENT_RESULTS))
        self.assertTrue(pdf_service.has_pdf_template(ReportType.ANNUAL_INTERNAL_AUDIT))
        for report_type in (ReportType.QUARTERLY, ReportType.DEPARTMENT_MONTHLY, ReportType.MANAGEMENT_PACK):
            self.assertFalse(pdf_service.has_pdf_template(report_type))

    def test_issue_refused_for_type_without_template(self):
        report = self._report(created_by=self.auditor, state=ReportState.APPROVED)
        _login_client(self.client, "rep_head")
        response = self.client.post(reverse("reports:report_issue", args=[report.pk]))
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.APPROVED)
        self.assertEqual(report.versions.count(), 0)
        self.assertEqual(self.rendered, [])
        self.assertFalse(AuditEvent.objects.filter(event_code="report_issued").exists())

    def test_preview_refused_for_type_without_template(self):
        report = self._report(created_by=self.auditor)
        _login_client(self.client, "rep_view")
        response = self.client.get(reverse("reports:report_pdf", args=[report.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.rendered, [])

    def test_engagement_results_still_issues(self):
        report = PeriodicReport(
            report_type=ReportType.ENGAGEMENT_RESULTS,
            engagement=self.engagement,
            period_year=2026,
            report_number=5,
            state=ReportState.APPROVED,
            created_by=self.auditor,
            approved_by=self.head,
            template_family=LEGACY_TEMPLATE,
            **REPORT_DETAILS,
        )
        PeriodicReport.objects.bulk_create([report])
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_issue", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.ISSUED)

    def test_annual_report_pdf_carries_annual_title(self):
        report = self._report(created_by=self.auditor, report_type=ReportType.ANNUAL_INTERNAL_AUDIT)
        _login_client(self.client, "rep_view")
        self.client.get(reverse("reports:report_pdf", args=[report.pk]))
        self.assertIn("التقرير السنوي للتدقيق الداخلي", self.rendered[-1])
        self.assertNotIn("<h1>تقرير نتائج تدقيق الأعمال</h1>", self.rendered[-1])
