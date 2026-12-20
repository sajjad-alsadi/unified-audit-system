import io
from datetime import date

import openpyxl
from django.urls import reverse

from apps.periodic_review.models import Result
from apps.periodic_review.models import TransactionType
from apps.reports.services import compute_periodic_review_summary

from tests.test_periodic_review import PeriodicReviewSetup
from tests.test_periodic_review import _login

EXPORT_HEADERS_AR = [
    "تاريخ العملية",
    "نوع المعاملة",
    "الشعبة",
    "المدقق",
    "النتيجة",
    "الملاحظة المرتبطة",
    "آخر تعديل",
]


class PeriodicReviewAnalyticsTests(PeriodicReviewSetup):
    def test_summary_counts_and_rate(self):
        self.create_review(result=Result.ACCEPTED)
        self.create_review(result=Result.VIOLATION)
        summary = compute_periodic_review_summary(2026)
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["accepted"], 1)
        self.assertEqual(summary["violation"], 1)
        self.assertEqual(summary["returned"], 0)
        self.assertEqual(summary["violation_rate"], 50.0)

    def test_summary_empty_year(self):
        summary = compute_periodic_review_summary(1999)
        self.assertEqual(summary["total"], 0)
        self.assertIsNone(summary["violation_rate"])

    def test_summary_quarter_filter(self):
        self.create_review(transaction_date=date(2026, 11, 30))
        self.create_review(transaction_date=date(2026, 2, 15))
        summary = compute_periodic_review_summary(2026, "q1")
        self.assertEqual(summary["total"], 1)
        self.assertEqual([row["month"] for row in summary["monthly"]], [1, 2, 3])

    def test_summary_by_type_and_entity_and_auditor(self):
        self.create_review(result=Result.VIOLATION)
        summary = compute_periodic_review_summary(2026)
        balance_row = next(
            row
            for row in summary["by_type"]
            if row["label"] == TransactionType.BALANCE_RECONCILIATION.label
        )
        self.assertEqual(balance_row["total"], 1)
        self.assertEqual(balance_row["violation"], 1)
        self.assertEqual(summary["by_entity"][0]["total"], 1)
        self.assertEqual(summary["by_auditor"][0]["total"], 1)

    def test_dashboard_section_shows_indicators(self):
        self.create_review(result=Result.VIOLATION)
        _login(self.client, "planner")
        response = self.client.get(reverse("reports:kpi_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "مؤشرات سجل الأعمال الرقابية الدورية")
        self.assertContains(response, "نسبة المخالفات")
        self.assertContains(response, "التوزيع حسب نوع المعاملة")

    def test_dashboard_section_empty_state(self):
        _login(self.client, "planner")
        response = self.client.get(reverse("reports:kpi_dashboard") + "?year=1999")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "لا قيود ضمن هذه التصفية.")


class PeriodicReviewExportTests(PeriodicReviewSetup):
    def _export(self, query=""):
        _login(self.client, "watcher")
        return self.client.get(reverse("periodic_review:export") + query)

    def test_untrusted_text_and_failed_log(self):
        from unittest.mock import patch
        self.entity.name_ar = "=1+2"
        self.entity.save()
        self.create_review()
        book = openpyxl.load_workbook(io.BytesIO(b"".join(self._export().streaming_content)))
        self.assertEqual(book.active["C2"].data_type, "s")
        with patch("apps.periodic_review.views.record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.client.get(reverse("periodic_review:export"))

    def test_export_xlsx_content(self):
        self.create_review()
        self.create_review(result=Result.VIOLATION, finding=self.finding)
        response = self._export()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        workbook = openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content)))
        sheet = workbook.active
        self.assertTrue(sheet.sheet_view.rightToLeft)
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(rows[0], tuple(EXPORT_HEADERS_AR))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][3], self.auditor.full_name)
        self.assertEqual(rows[1][5], self.finding.title_ar)
        self.assertEqual(rows[2][5], "—")

    def test_export_respects_filters(self):
        self.create_review()
        self.create_review(transaction_type=TransactionType.RECEIPTS)
        response = self._export("?type=receipts")
        self.assertEqual(response.status_code, 200)
        workbook = openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content)))
        self.assertEqual(len(list(workbook.active.iter_rows(values_only=True))), 2)

    def test_export_requires_dashboard_view(self):
        _login(self.client, "sysroot")
        self.assertEqual(self.client.get(reverse("periodic_review:export")).status_code, 403)
        _login(self.client, "client1")
        self.assertEqual(self.client.get(reverse("periodic_review:export")).status_code, 403)

    def test_export_allowed_for_viewer(self):
        response = self._export()
        self.assertEqual(response.status_code, 200)
