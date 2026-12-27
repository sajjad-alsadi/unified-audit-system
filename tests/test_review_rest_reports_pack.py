"""ن-12: سباق إنشاء تقرير الحزمة ونسخها لا يعطي 500. ن-15: أحداث الحزمة تحمل IP وتصدير المؤشرات مسجَّل."""
from unittest import mock

from django.urls import reverse
from django.utils import translation

from apps.auditlog.models import AuditEvent
from apps.reports import management_pack
from apps.reports.models import PeriodicReport, ReportType
from tests import test_management_pack as pack_tests


class PackRaceTests(pack_tests.ManagementPackBase):
    def test_report_number_collision_is_retried_with_a_new_number(self):
        PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, period_quarter="q1", report_number=1, created_by=self.head
        )
        # رقم قديم (1) محسوب قبل أن يُنشئ طلب متزامن التقرير رقم 1، ثم الرقم الصحيح.
        with mock.patch.object(management_pack, "_next_report_number", side_effect=[1, 2]):
            report = management_pack.get_or_create_pack_report(2026, self.head)
        self.assertEqual(report.report_number, 2)
        self.assertEqual(report.report_type, ReportType.MANAGEMENT_PACK)

    def test_persistent_collision_is_a_validation_error_not_a_server_error(self):
        PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, period_quarter="q1", report_number=1, created_by=self.head
        )
        self._login()
        with mock.patch.object(management_pack, "_next_report_number", return_value=1):
            response = self._post()
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PeriodicReport.objects.filter(report_type=ReportType.MANAGEMENT_PACK).exists())

    def test_version_numbering_runs_under_a_lock_on_the_report(self):
        report = management_pack.get_or_create_pack_report(2026, self.head)
        real = PeriodicReport.objects.select_for_update
        with mock.patch.object(PeriodicReport.objects, "select_for_update", side_effect=real) as spy:
            with mock.patch.object(
                management_pack, "render_management_pack_pdf_bytes", return_value=self._minimal_pdf()
            ):
                management_pack.generate_and_distribute(report, self.head, "2026-12-01", "تسليم يدوي")
        self.assertTrue(spy.called)


class PackLanguageTests(pack_tests.ManagementPackBase):
    def test_printed_in_arabic_whatever_the_interface_language(self):
        printed = {}
        for lang in ("ar", "en"):
            with translation.override(lang), mock.patch("apps.reports.pdf.html_to_pdf", side_effect=lambda html: html):
                printed[lang] = management_pack.render_management_pack_pdf_bytes(2026, version_no=1)
                self.assertEqual(translation.get_language(), lang)
        self.assertEqual(printed["en"], printed["ar"])


class PackAuditContextTests(pack_tests.ManagementPackBase):
    def test_pack_events_carry_client_ip(self):
        self._login()
        self._post()
        for code in ("management_pack_generated", "report_distributed"):
            event = AuditEvent.objects.filter(event_code=code).latest("created_at")
            self.assertTrue(event.ip_address, code)

    def test_kpi_export_is_audited(self):
        self._login()
        response = self.client.get(reverse("reports:kpi_export"), {"year": 2026, "quarter": "q2"})
        self.assertEqual(response.status_code, 200)
        event = AuditEvent.objects.get(event_code="kpi_exported")
        self.assertEqual(event.detail["year"], 2026)
        self.assertEqual(event.detail["quarter"], "q2")
        self.assertTrue(event.ip_address)

    def test_kpi_export_fails_closed_when_audit_fails(self):
        self._login()
        with mock.patch("apps.reports.views.record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                self.client.get(reverse("reports:kpi_export"), {"year": 2026})

