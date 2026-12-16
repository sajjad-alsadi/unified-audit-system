from datetime import date, timedelta
from io import BytesIO
from unittest import mock, skipUnless

import pikepdf
from django.urls import reverse
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.findings.models import Severity, Status
from apps.planning.models import AnnualPlan
from apps.reports import distribution as distribution_service
from apps.reports import management_pack
from apps.reports.catalog import CATALOG, CatalogFormat, CatalogPeriodicity
from apps.reports.models import (
    PeriodicReport,
    RecipientEntity,
    ReportDistribution,
    ReportType,
)
from apps.reports.pdf import weasyprint_available
from apps.reports.services import compute_kpis
from tests.test_reports import ReportsBase, _login_client


class ManagementPackBase(ReportsBase):
    def setUp(self):
        super().setUp()
        self.now = timezone.now()

    def _login(self, username="rep_head"):
        _login_client(self.client, username)

    def _minimal_pdf(self):
        buffer = BytesIO()
        with pikepdf.new() as pdf:
            pdf.add_blank_page()
            pdf.save(buffer)
        return buffer.getvalue()

    def _post(self, **overrides):
        data = {
            "year": 2026,
            "distributed_on": timezone.localdate().isoformat(),
            "channel": "تسليم يدوي",
        }
        data.update(overrides)
        with mock.patch.object(
            management_pack, "render_management_pack_pdf_bytes", return_value=self._minimal_pdf()
        ):
            return self.client.post(reverse("reports:management_pack_generate"), data, follow=True)

    def _material_finding(self, **extra):
        return self._make_finding(
            title_ar="ملاحظة جوهرية",
            severity=Severity.HIGH,
            is_material=True,
            opened=self.now - timedelta(days=10),
            **extra,
        )

    def _next_year_plan(self):
        plan = AnnualPlan.objects.create(year=2027, title_ar="خطة 2027", created_by=self.head)
        plan.status = "internally_approved"
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.head
        plan.save()
        plan.external_decision_date = date(2027, 1, 15)
        plan.external_decision_ref = "قرار 2027"
        plan.external_decision_recorded_by = self.head
        plan.external_decision_recorded_at = timezone.now()
        plan.status = "effective"
        plan.save()
        return plan


class PackCatalogTests(ManagementPackBase):
    def test_pack_type_and_recipient_registered(self):
        self.assertIn("management_pack", ReportType.values)
        self.assertIn("internal_audit_head", RecipientEntity.values)

    def test_catalog_entry_pdf_on_demand(self):
        meta = CATALOG[ReportType.MANAGEMENT_PACK]
        self.assertEqual(meta["periodicity"], CatalogPeriodicity.ON_DEMAND)
        self.assertEqual(meta["format"], CatalogFormat.PDF)

    def test_create_form_excludes_pack_type(self):
        self._login("rep_aud")
        response = self.client.get(reverse("reports:report_create"))
        self.assertNotContains(response, 'value="management_pack"')
        response = self.client.post(
            reverse("reports:report_create"),
            {"report_type": "management_pack", "period_year": 2026},
        )
        self.assertEqual(PeriodicReport.objects.filter(report_type=ReportType.MANAGEMENT_PACK).count(), 0)


class PackContextTests(ManagementPackBase):
    def test_kpi_rows_match_compute_kpis(self):
        context = management_pack.build_pack_context(year=2026)
        kpis = compute_kpis(year=2026)
        regulatory = {row["key"]: row for row in context["kpi_rows"] if row["group"] == "regulatory"}
        performance = {row["key"]: row for row in context["kpi_rows"] if row["group"] == "performance"}
        for kpi in kpis["regulatory"]:
            self.assertEqual(regulatory[kpi["key"]]["value"], kpi["value"])
            self.assertEqual(regulatory[kpi["key"]]["ok"], kpi["ok"])
        for kpi in kpis["performance"]:
            if "value" in kpi:
                self.assertEqual(performance[kpi["key"]]["value"], kpi["value"])
            self.assertEqual(performance[kpi["key"]]["ok"], kpi["ok"])

    def test_material_findings_listed_and_closed_excluded(self):
        material = self._material_finding()
        self._material_finding(finding_number=2, status=Status.CLOSED, closed=self.now)
        context = management_pack.build_pack_context(year=2026)
        self.assertEqual([row["pk"] for row in context["material_findings"]], [material.pk])
        self.assertEqual(context["material_findings"][0]["age_days"], 10)

    def test_overdue_lists_only_open_past_due(self):
        overdue = self._material_finding()
        self._material_finding(finding_number=2)
        self._material_finding(finding_number=3, status=Status.CLOSED, closed=self.now)
        Finding_model = type(overdue)
        Finding_model.objects.filter(pk=overdue.pk).update(
            closure_due_date=timezone.localdate() - timedelta(days=3)
        )
        context = management_pack.build_pack_context(year=2026)
        self.assertEqual([row["pk"] for row in context["overdue_findings"]], [overdue.pk])
        self.assertEqual(context["overdue_findings"][0]["days_late"], 3)

    def test_annual_plan_current_and_next(self):
        next_plan = self._next_year_plan()
        context = management_pack.build_pack_context(year=2026)
        self.assertEqual(context["current_plan"].year, 2026)
        self.assertEqual(context["next_plan"], next_plan)

    def test_summary_counts(self):
        self._material_finding()
        context = management_pack.build_pack_context(year=2026)
        self.assertEqual(context["summary"]["material_open"], 1)

    def test_charts_use_pdf_palette_and_match_series(self):
        context = management_pack.build_pack_context(year=2026)
        svg = context["charts"]["high_severity_trend"]
        self.assertIn("#127d8e", svg)
        kpis = compute_kpis(year=2026)
        series = {kpi["key"]: kpi for kpi in kpis["performance"]}["high_severity_trend"]["series"]
        for entry in series:
            self.assertIn(f'data-value="{entry["count"]}"', svg)


class PackGenerationTests(ManagementPackBase):
    def test_generate_creates_report_version_and_distribution(self):
        self._material_finding()
        self._login()
        response = self._post()
        report = PeriodicReport.objects.get(report_type=ReportType.MANAGEMENT_PACK, period_year=2026)
        self.assertEqual(report.report_number, 1)
        version = report.versions.get()
        self.assertEqual(version.version_no, 1)
        self.assertTrue(version.sha256)
        self.assertFalse(version.is_watermarked)
        distribution = ReportDistribution.objects.get(version=version)
        self.assertEqual(distribution.recipient_entity, RecipientEntity.INTERNAL_AUDIT_HEAD)
        self.assertTrue(
            AuditEvent.objects.filter(event_code="management_pack_generated", object_id=str(report.pk)).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(event_code="report_distributed", object_id=str(distribution.pk)).exists()
        )

    def test_second_generation_appends_new_version(self):
        self._login()
        self._post()
        self._post()
        report = PeriodicReport.objects.get(report_type=ReportType.MANAGEMENT_PACK, period_year=2026)
        self.assertEqual(report.versions.count(), 2)
        self.assertEqual(
            sorted(report.versions.values_list("version_no", flat=True)), [1, 2]
        )

    def test_channel_required(self):
        self._login()
        self._post(channel="")
        self.assertEqual(PeriodicReport.objects.filter(report_type=ReportType.MANAGEMENT_PACK).count(), 0)

    def test_permission_required(self):
        self._login("rep_aud")
        response = self._post()
        self.assertEqual(response.status_code, 403)

    def test_distribution_download_protected_with_password(self):
        self._login()
        response = self._post()
        distribution = ReportDistribution.objects.get()
        password = distribution_service.distribution_password(distribution)
        download = self.client.get(reverse("reports:distribution_download", args=[distribution.pk]))
        self.assertEqual(download.status_code, 200)
        with self.assertRaises(pikepdf._core.PasswordError):
            pikepdf.open(BytesIO(download.content))
        with pikepdf.open(BytesIO(download.content), password=password) as pdf:
            self.assertTrue(len(pdf.pages) >= 1)


class PackViewsTests(ManagementPackBase):
    def test_preview_view_renders_for_head(self):
        self._login()
        response = self.client.get(reverse("reports:management_pack"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "حزمة التقرير الإداري")

    def test_preview_view_forbidden_without_permission(self):
        self._login("rep_aud")
        response = self.client.get(reverse("reports:management_pack"))
        self.assertEqual(response.status_code, 403)

    def test_preview_english_path(self):
        self._login()
        response = self.client.get("/en/reports/management-pack/")
        self.assertEqual(response.status_code, 200)

    def test_pack_report_detail_renders(self):
        self._login()
        self._post()
        report = PeriodicReport.objects.get(report_type=ReportType.MANAGEMENT_PACK, period_year=2026)
        response = self.client.get(reverse("reports:report_detail", args=[report.pk]))
        self.assertEqual(response.status_code, 200)


class PackPdfTests(ManagementPackBase):
    @skipUnless(weasyprint_available(), "WeasyPrint غير متاح محلياً (بلا pango)")
    def test_pdf_bytes_render(self):
        self._material_finding()
        content = management_pack.render_management_pack_pdf_bytes(
            year=2026, watermarked=False, version_no=1
        )
        self.assertTrue(content.startswith(b"%PDF"))
