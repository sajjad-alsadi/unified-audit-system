from datetime import date

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override

from apps.planning.models import AnnualPlan
from apps.reports.catalog import CATALOG, CatalogFormat, CatalogPeriodicity
from apps.reports.models import AnnualAuditOpinion, PeriodicReport, ReportState, ReportType
from apps.reports.pdf import build_report_context
from tests.base import enable_mfa, totp_now
from tests.test_reports import ReportsBase, _login_client


class AnnualReportBase(ReportsBase):
    def _make_annual(self, year=2026, number=1, state=ReportState.DRAFT):
        report = PeriodicReport.objects.create(
            report_type=ReportType.ANNUAL_INTERNAL_AUDIT,
            period_year=year,
            report_number=number,
            state=state,
            created_by=self.auditor,
            submitted_by=self.auditor if state == ReportState.UNDER_REVIEW else None,
        )
        report.refresh_from_db()
        return report

    def _make_opinion(self, report, body="رأي مهني مستقل: أنظمة الرقابة الداخلية والحوكمة وإدارة المخاطر كافية وفعّالة."):
        return AnnualAuditOpinion.objects.create(report=report, body=body, prepared_by=self.auditor)

    def _make_effective_plan(self, year, title="خطة السنة"):
        plan = AnnualPlan.objects.create(year=year, title_ar=title, created_by=self.head)
        plan.status = "internally_approved"
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.head
        plan.save()
        plan.external_decision_date = date(year, 1, 15)
        plan.external_decision_ref = f"قرار {year}"
        plan.external_decision_recorded_by = self.head
        plan.external_decision_recorded_at = timezone.now()
        plan.status = "effective"
        plan.save()
        return plan


class AnnualTypeAndCatalogTests(AnnualReportBase):
    def test_annual_type_registered(self):
        self.assertIn("annual_internal_audit", ReportType.values)

    def test_catalog_entry_annual_pdf_for_delegated_manager(self):
        meta = CATALOG[ReportType.ANNUAL_INTERNAL_AUDIT]
        self.assertEqual(meta["periodicity"], CatalogPeriodicity.ANNUAL)
        self.assertEqual(meta["format"], CatalogFormat.PDF)
        self.assertIn("annual_internal_audit", [value for value, _ in ReportType.choices])

    def test_create_annual_report_via_view(self):
        _login_client(self.client, "rep_aud")
        response = self.client.post(
            reverse("reports:report_create"),
            {"report_type": "annual_internal_audit", "period_year": 2026},
        )
        self.assertEqual(response.status_code, 302)
        report = PeriodicReport.objects.get(
            report_type=ReportType.ANNUAL_INTERNAL_AUDIT, period_year=2026
        )
        self.assertEqual(report.period_quarter, "")
        self.assertEqual(report.state, ReportState.DRAFT)


class AnnualOpinionWorkflowTests(AnnualReportBase):
    def test_approve_blocked_without_complete_opinion(self):
        report = self._make_annual(state=ReportState.UNDER_REVIEW)
        with self.assertRaises(ValidationError):
            report.state = ReportState.APPROVED
            report.save()

    def test_approve_view_blocks_without_opinion_and_keeps_state(self):
        report = self._make_annual(state=ReportState.UNDER_REVIEW)
        _login_client(self.client, "rep_head")
        response = self.client.post(reverse("reports:report_approve", args=[report.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)

    def test_opinion_write_requires_report_create(self):
        report = self._make_annual()
        _login_client(self.client, "rep_sup")
        response = self.client.post(
            reverse("reports:annual_opinion_write", args=[report.pk]), {"body": "نص الرأي"}
        )
        self.assertEqual(response.status_code, 403)

    def test_opinion_write_by_auditor_and_self_approval_rejected(self):
        report = self._make_annual()
        _login_client(self.client, "rep_aud")
        response = self.client.post(
            reverse("reports:annual_opinion_write", args=[report.pk]), {"body": "نص الرأي المهني."}
        )
        self.assertEqual(response.status_code, 302)
        opinion = AnnualAuditOpinion.objects.get(report=report)
        self.assertEqual(opinion.prepared_by, self.auditor)
        # فصل المهام: الكاتب لا يعتمد رأيه حتى لو امتلك report.approve (head يكتب ثم يعتمد نفسه)
        response = self.client.post(reverse("reports:annual_opinion_approve", args=[report.pk]))
        self.assertIn(response.status_code, (403, 400))
        opinion.refresh_from_db()
        self.assertIsNone(opinion.approved_at)

    def test_head_cannot_approve_own_opinion(self):
        report = self._make_annual()
        opinion = AnnualAuditOpinion.objects.create(
            report=report, body="نص", prepared_by=self.head
        )
        _login_client(self.client, "rep_head")
        response = self.client.post(reverse("reports:annual_opinion_approve", args=[report.pk]))
        self.assertIn(response.status_code, (403, 400))
        opinion.refresh_from_db()
        self.assertIsNone(opinion.approved_at)

    def test_head_approves_auditor_opinion(self):
        report = self._make_annual()
        opinion = self._make_opinion(report)
        _login_client(self.client, "rep_head")
        response = self.client.post(reverse("reports:annual_opinion_approve", args=[report.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        opinion.refresh_from_db()
        self.assertEqual(opinion.approved_by, self.head)
        self.assertIsNotNone(opinion.approved_at)
        self.assertTrue(opinion.is_complete)

    def test_approved_opinion_is_frozen(self):
        report = self._make_annual()
        opinion = self._make_opinion(report)
        opinion.approved_by = self.head
        opinion.approved_at = timezone.now()
        opinion.save()
        with self.assertRaises(ValidationError):
            opinion.body = "تعديل بعد الاعتماد"
            opinion.save()

    def test_full_cycle_approve_succeeds_after_complete_opinion(self):
        report = self._make_annual()
        self._make_opinion(report)
        opinion = AnnualAuditOpinion.objects.get(report=report)
        opinion.approved_by = self.head
        opinion.approved_at = timezone.now()
        opinion.save()
        report.state, report.submitted_by = ReportState.UNDER_REVIEW, self.auditor
        report.reviewed_by = self.supervisor  # ن-11: الاعتماد يلي مراجعة الشعبة.
        report.save()
        _login_client(self.client, "rep_head")
        response = self.client.post(reverse("reports:report_approve", args=[report.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.APPROVED)

    def test_non_annual_report_ignores_opinion_requirement(self):
        report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY,
            period_year=2026,
            period_quarter="q1",
            report_number=1,
            state=ReportState.UNDER_REVIEW,
            created_by=self.auditor,
            submitted_by=self.auditor,
            reviewed_by=self.supervisor,  # ن-11: الاعتماد يلي مراجعة الشعبة.
        )
        report.state = ReportState.APPROVED
        report.save()  # لا قيد رأي على النوع غير السنوي
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.APPROVED)


class AnnualReportSurfaceTests(AnnualReportBase):
    def test_detail_renders_ar_and_en(self):
        report = self._make_annual()
        _login_client(self.client, "rep_head")
        with override("ar"):
            response = self.client.get(reverse("reports:report_detail", args=[report.pk]))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "الرأي المهني")
        with override("en"):
            response = self.client.get(reverse("reports:report_detail", args=[report.pk]))
            self.assertEqual(response.status_code, 200)

    def test_detail_shows_next_year_plan_link(self):
        report = self._make_annual()
        self._make_effective_plan(2027, title="خطة 2027")
        _login_client(self.client, "rep_head")
        response = self.client.get(reverse("reports:report_detail", args=[report.pk]))
        self.assertContains(response, "خطة 2027")

    def test_detail_without_next_year_plan_shows_placeholder(self):
        report = self._make_annual()
        _login_client(self.client, "rep_head")
        response = self.client.get(reverse("reports:report_detail", args=[report.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "غير مرتبطة")

    def test_pdf_context_includes_kpis_opinion_and_plan(self):
        report = self._make_annual()
        opinion = self._make_opinion(report)
        opinion.approved_by = self.head
        opinion.approved_at = timezone.now()
        opinion.save()
        self._make_effective_plan(2027, title="خطة 2027")
        context = build_report_context(report)
        self.assertIn("annual_kpis", context)
        self.assertEqual(context["annual_kpis"]["year"], 2026)
        self.assertEqual(context["annual_opinion"], opinion)
        self.assertEqual(context["next_year_plan"].title_ar, "خطة 2027")

    def test_pdf_context_annual_kpis_whole_year_no_quarter(self):
        report = self._make_annual()
        context = build_report_context(report)
        self.assertIsNone(context["annual_kpis"]["quarter"])
