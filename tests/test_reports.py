import io

import openpyxl

from datetime import date
from datetime import datetime
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement
from apps.engagements.models import next_sequence
from apps.findings.models import Finding, RootCauseCategory
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.findings.models import Status
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.reports import services
from apps.reports.models import PeriodicReport
from apps.reports.models import ReportState
from apps.reports.models import ReportTextVersion
from apps.reports.models import TextKey
from apps.universe.models import AuditableEntity
from tests.base import REPORT_DETAILS, TEST_PASSWORD
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import open_register
from tests.base import totp_now


def _login_client(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class ReportsBase(TestCase):
    def setUp(self):
        call_command("seed_roles", stdout=StringIO())
        open_register()
        self.head = make_user("rep_head", role_code="head")
        self.supervisor = make_user("rep_sup", role_code="supervisor")
        self.auditor = make_user("rep_aud", role_code="auditor")
        self.viewer = make_user("rep_view", role_code="viewer")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        plan.status = "internally_approved"
        plan.internal_approved_at = timezone.now()
        plan.internal_approved_by = self.head
        plan.save()
        plan.external_decision_date = date(2026, 1, 15)
        plan.external_decision_ref = "قرار الإدارة العليا"
        plan.external_decision_recorded_by = self.head
        plan.external_decision_recorded_at = timezone.now()
        plan.status = "effective"
        plan.save()
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q1",
            linked_entity=AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department"),
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=MandatoryReference.objects.get(code="iso_27001"),
            planned_hours=120,
            created_by=self.head,
            updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q1",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تقارير",
            linked_entity=item.linked_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )

    def _make_finding(self, finding_number=1, status="open", opened=None, closed=None, **extra):
        fields = dict(
            engagement=self.engagement,
            prepared_by=self.head,
            finding_number=str(finding_number),
            title_ar="ملاحظة اختبار",
            statement="الواقع",
            cause="السبب",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="الأثر",
            recommendation_summary="التوصية",
            finding_type="operating_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
        )
        fields.update(extra)
        instance = Finding(**fields)
        instance._refresh_derived()
        instance.status = status
        instance.closed_at = closed
        if status == Status.APPROVED:
            instance.approved_by = self.head
            instance.approved_at = opened or timezone.now()
        Finding.objects.bulk_create([instance])
        historical = {}
        if opened is not None:
            historical["opened_at"] = opened
        if closed is not None:
            historical["closed_at"] = closed
        if historical:
            Finding.objects.filter(pk=instance.pk).update(**historical)
        return Finding.objects.get(pk=instance.pk)


class KpiTests(ReportsBase):
    def test_kpis_structure_all_nine(self):
        kpis = services.compute_kpis(year=2026)
        self.assertEqual([item["key"] for item in kpis["regulatory"]], [
            "regulatory_unprocessed",
            "material_open",
            "aml_material_open",
            "aml_minor_open",
        ])
        self.assertEqual([item["key"] for item in kpis["performance"]], [
            "closure_rate",
            "avg_closure_days",
            "repeat_rate",
            "plan_compliance",
            "high_severity_trend",
        ])

    def test_material_open_within_limit_is_ok(self):
        now = timezone.now()
        for index in range(1, 4):
            self._make_finding(
                finding_number=index,
                status="open",
                opened=now - timezone.timedelta(days=10),
                is_material=True,
            )
        kpis = {item["key"]: item for item in services.compute_regulatory_kpis(now=now)}
        self.assertEqual(kpis["material_open"]["value"], 3)
        self.assertTrue(kpis["material_open"]["ok"])

    def test_material_open_exceeding_age_violates(self):
        now = timezone.now()
        self._make_finding(status="open", opened=now - timezone.timedelta(days=45), is_material=True)
        kpis = {item["key"]: item for item in services.compute_regulatory_kpis(now=now)}
        self.assertFalse(kpis["material_open"]["ok"])

    def test_aml_material_violation_unacceptable(self):
        now = timezone.now()
        self._make_finding(status="open", opened=now, is_material=True, risk_category=RiskCategory.AML_CTF)
        kpis = {item["key"]: item for item in services.compute_regulatory_kpis(now=now)}
        self.assertFalse(kpis["aml_material_open"]["ok"])


class ReportLifecycleTests(ReportsBase):
    def test_sequential_numbering_within_year(self):
        _login_client(self.client, "rep_head")
        for _ in range(2):
            response = self.client.post(
                reverse("reports:report_create"),
                {"report_type": "quarterly", "period_year": 2026, "period_quarter": "q1"},
            )
            self.assertEqual(response.status_code, 302)
        numbers = list(
            PeriodicReport.objects.filter(period_year=2026)
            .order_by("report_number")
            .values_list("report_number", flat=True)
        )
        self.assertEqual(numbers, [1, 2])

    def test_invalid_state_transition_guard(self):
        report = PeriodicReport.objects.create(
            report_type="quarterly",
            period_year=2026,
            period_quarter="q1",
            report_number=1,
            created_by=self.head,
        )
        report.state = ReportState.APPROVED
        with self.assertRaises(ValidationError):
            report.save()
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.DRAFT)

    def test_full_cycle_through_views(self):
        from apps.reports import pdf as pdf_service
        from unittest import skipUnless

        @skipUnless(pdf_service.weasyprint_available(), "WeasyPrint (pango) unavailable")
        def run(self):
            # فصل المهام (ع-02): مُعِدّ ومراجع ومعتمد مختلفون؛ لا يقود مستخدم واحد الدورة كاملة.
            _login_client(self.client, "rep_aud")
            self.client.post(
                reverse("reports:report_create"),
                {"report_type": "engagement_results", "period_year": 2026, "period_quarter": "q1", "engagement": self.engagement.pk},
            )
            report = PeriodicReport.objects.get(period_year=2026, report_number=1)
            self.client.post(reverse("reports:report_details_edit", args=[report.pk]), {**REPORT_DETAILS, "seen_fingerprint": report.details_fingerprint()})
            self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
            report.refresh_from_db()
            self.assertEqual(report.state, ReportState.UNDER_REVIEW)
            _login_client(self.client, "rep_sup")
            self.client.post(reverse("reports:report_review", args=[report.pk]))
            _login_client(self.client, "rep_head")
            self.client.post(reverse("reports:report_approve", args=[report.pk]))
            report.refresh_from_db()
            self.assertEqual(report.state, ReportState.APPROVED)
            self.client.post(reverse("reports:report_issue", args=[report.pk]))
            report.refresh_from_db()
            self.assertEqual(report.state, ReportState.ISSUED)
            self.assertEqual(report.versions.count(), 1)
            sha_first = report.versions.get().sha256
            # م-36: التصحيح يتطلب سبباً مسجَّلاً.
            make_user("rep_deputy", role_code="head", head_title="deputy")
            self.client.post(reverse("reports:report_correct", args=[report.pk]), {"reason": "تصويب"})
            _login_client(self.client, "rep_deputy")
            self.client.post(reverse("reports:correction_approve", args=[report.corrections.get().pk]))
            report.refresh_from_db()
            self.assertEqual(report.state, ReportState.CORRECTED)
            self.assertEqual(report.versions.count(), 2)
            self.assertNotEqual(report.versions.order_by("version_no")[0].sha256, report.versions.order_by("version_no")[1].sha256)
            self.assertTrue(AuditEvent.objects.filter(event_code="report_issued").exists())
            self.assertTrue(AuditEvent.objects.filter(event_code="report_corrected").exists())
            self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
            report.refresh_from_db()
            self.assertEqual(report.state, ReportState.CORRECTED)

        run(self)

    def test_return_draft_then_reapprove(self):
        report = PeriodicReport.objects.create(
            report_type="quarterly",
            period_year=2026,
            period_quarter="q1",
            report_number=1,
            created_by=self.head,
        )
        report.state, report.submitted_by = ReportState.UNDER_REVIEW, self.head
        report.save()
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_return_draft", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.DRAFT)


class ReportScreenPermissionTests(ReportsBase):
    def test_anonymous_redirect_to_login(self):
        response = self.client.get(reverse("reports:list"))
        self.assertEqual(response.status_code, 302)

    def test_viewer_cannot_create_but_can_view(self):
        _login_client(self.client, "rep_view")
        self.assertEqual(self.client.get(reverse("reports:list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:kpi_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:report_create")).status_code, 403)

    def test_auditor_can_create_cannot_approve(self):
        _login_client(self.client, "rep_aud")
        response = self.client.post(
            reverse("reports:report_create"),
            {"report_type": "quarterly", "period_year": 2026, "period_quarter": "q1"},
        )
        self.assertEqual(response.status_code, 302)
        report = PeriodicReport.objects.get(period_year=2026, report_number=1)
        # ن-11: المُعِدّ يقدّم للمراجعة، والمراجع يؤكد المراجعة خطوةً مستقلة.
        self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        self.assertEqual(self.client.post(reverse("reports:report_approve", args=[report.pk])).status_code, 403)
        _login_client(self.client, "rep_sup")
        self.client.post(reverse("reports:report_review", args=[report.pk]))
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_approve", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.APPROVED)
        _login_client(self.client, "rep_sup")
        response = self.client.post(reverse("reports:report_issue", args=[report.pk]))
        self.assertEqual(response.status_code, 403)

    def test_ar_and_en_paths_render(self):
        _login_client(self.client, "rep_head")
        self.assertEqual(self.client.get(reverse("reports:list")).status_code, 200)
        self.assertEqual(self.client.get("/en/reports/").status_code, 200)
        self.assertEqual(self.client.get(reverse("reports:kpi_dashboard")).status_code, 200)
        self.assertEqual(self.client.get("/en/reports/kpis/").status_code, 200)


class ReportTextsTests(ReportsBase):
    def test_text_version_created_and_audited(self):
        _login_client(self.client, "rep_head")
        response = self.client.post(
            reverse("reports:text_create"),
            {"text_key": TextKey.INTRODUCTION, "body": "مقدمة ثابتة", "effective_from": "2026-01-01"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ReportTextVersion.objects.filter(text_key=TextKey.INTRODUCTION).exists())
        self.assertTrue(AuditEvent.objects.filter(event_code="report_texts_updated").exists())

    def test_text_accepts_the_display_date_format_and_arabic_digits(self):
        _login_client(self.client, "rep_head")
        for raw in ("2026/01/05", "٢٠٢٦/٠١/٠٦"):
            response = self.client.post(
                reverse("reports:text_create"), {"text_key": TextKey.INTRODUCTION, "body": f"نص {raw}", "effective_from": raw}
            )
            self.assertEqual(response.status_code, 302, raw)
        self.assertEqual(
            sorted(d.isoformat() for d in ReportTextVersion.objects.values_list("effective_from", flat=True)), ["2026-01-05", "2026-01-06"]
        )

    def test_text_rejects_the_ambiguous_us_date_format(self):
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:text_create"), {"text_key": TextKey.INTRODUCTION, "body": "نص", "effective_from": "01/05/2026"})
        self.assertEqual(ReportTextVersion.objects.count(), 0)

    def test_text_requires_valid_date(self):
        _login_client(self.client, "rep_head")
        self.client.post(
            reverse("reports:text_create"),
            {"text_key": TextKey.INTRODUCTION, "body": "نص", "effective_from": "not-a-date"},
        )
        self.assertEqual(ReportTextVersion.objects.count(), 0)

    def test_texts_manage_permission_denied_for_supervisor(self):
        _login_client(self.client, "rep_sup")
        self.assertEqual(self.client.get(reverse("reports:text_list")).status_code, 403)


class KpiExportTests(ReportsBase):
    def test_export_requires_login(self):
        response = self.client.get(reverse("reports:kpi_export"))
        self.assertEqual(response.status_code, 302)

    def test_viewer_exports_kpis_with_quarter_scope(self):
        _login_client(self.client, "rep_view")
        response = self.client.get(reverse("reports:kpi_export"), {"year": 2026, "quarter": "q1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        workbook = openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content)))
        sheet = workbook.active
        self.assertEqual(sheet.cell(row=1, column=2).value, "2026 — الربع الأول")


class ReportDistributeDateTests(ReportsBase):
    def _make_report_with_version(self):
        from apps.reports.models import ReportVersion, ReportType

        report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, report_number=1, created_by=self.head
        )
        version = ReportVersion(report=report, version_no=1, created_by=self.head)
        version.file.save("v1.pdf", io.BytesIO(b"%PDF-1.4 test"), save=True)
        return report

    def test_distribute_rejects_invalid_date_with_message_not_500(self):
        from apps.reports.models import ReportDistribution

        report = self._make_report_with_version()
        _login_client(self.client, "rep_head")
        response = self.client.post(
            reverse("reports:report_distribute", args=[report.pk]),
            {"recipient_entity": "compliance", "channel": "hand", "distributed_on": "not-a-date"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ReportDistribution.objects.filter(version__report=report).count(), 0)

    def test_distribute_accepts_the_display_date_format_and_arabic_digits(self):
        from apps.reports.models import ReportDistribution

        report = self._make_report_with_version()
        _login_client(self.client, "rep_head")
        for raw in ("2026/01/02", "٢٠٢٦/٠١/٠٣"):
            response = self.client.post(
                reverse("reports:report_distribute", args=[report.pk]), {"recipient_entity": "compliance", "channel": "hand", "distributed_on": raw}
            )
            self.assertEqual(response.status_code, 302, raw)
        self.assertEqual(
            sorted(d.isoformat() for d in ReportDistribution.objects.filter(version__report=report).values_list("distributed_on", flat=True)),
            ["2026-01-02", "2026-01-03"],
        )

    def test_distribute_accepts_valid_date(self):
        from apps.reports.models import ReportDistribution

        report = self._make_report_with_version()
        _login_client(self.client, "rep_head")
        response = self.client.post(
            reverse("reports:report_distribute", args=[report.pk]),
            {"recipient_entity": "compliance", "channel": "hand", "distributed_on": "2026-01-01"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ReportDistribution.objects.filter(version__report=report).count(), 1)


class ReportCreateRaceTests(ReportsBase):
    def test_report_create_retries_after_number_race(self):
        from unittest import mock

        from django.db import IntegrityError

        _login_client(self.client, "rep_head")
        real_create = PeriodicReport.objects.create
        attempts = {"n": 0}

        def flaky_create(*args, **kwargs):
            if attempts["n"] == 0:
                attempts["n"] += 1
                raise IntegrityError("uniq_report_number_per_year")
            return real_create(*args, **kwargs)

        with mock.patch.object(PeriodicReport.objects, "create", side_effect=flaky_create):
            response = self.client.post(
                reverse("reports:report_create"),
                {"report_type": "quarterly", "period_year": 2026, "period_quarter": "q1"},
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PeriodicReport.objects.filter(period_year=2026).count(), 1)
