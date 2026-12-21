"""م-41: جدولا «التقارير المُنشأة» و«الإصدارات السابقة» يعرضان الصفوف الموجودة لا الحالة الفارغة."""
from datetime import date

from django.urls import reverse

from apps.reports.models import PeriodicReport, ReportTextVersion, ReportType, TextKey
from tests import test_reports as reports_tests


class ReportListsShowRowsTests(reports_tests.ReportsBase):
    def test_report_list_renders_created_reports(self):
        report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY,
            period_year=2026,
            period_quarter="q1",
            report_number=7,
            created_by=self.auditor,
        )
        reports_tests._login_client(self.client, "rep_head")
        response = self.client.get(reverse("reports:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("reports:report_detail", args=[report.pk]))

    def test_text_list_renders_previous_versions(self):
        ReportTextVersion.objects.create(
            text_key=TextKey.INTRODUCTION,
            body="نص مقدمة اختباري مميز",
            effective_from=date(2026, 1, 1),
            created_by=self.head,
        )
        reports_tests._login_client(self.client, "rep_head")
        response = self.client.get(reverse("reports:text_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "نص مقدمة اختباري مميز")
