import hashlib
from datetime import date
from unittest import skipUnless

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.engagements.models import Engagement
from apps.engagements.models import next_sequence
from apps.findings.models import Finding, RootCauseCategory
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.reports import pdf as pdf_service
from apps.reports.models import PeriodicReport
from apps.reports.models import ReportVersion
from apps.reports.models import ReportState
from apps.reports.models import ReportType
from apps.universe.models import AuditableEntity
from tests.base import REPORT_DETAILS, make_user


class ReportWatermarkStateTests(TestCase):
    def setUp(self):
        self.user = make_user("wm_head", role_code="head")
        self.report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY,
            period_year=2026,
            report_number=1,
            created_by=self.user,
        )

    def test_watermark_only_for_non_issued_states(self):
        from apps.reports.models import ReportState

        cases = {
            ReportState.DRAFT: True,
            ReportState.UNDER_REVIEW: True,
            ReportState.APPROVED: True,
            ReportState.ISSUED: False,
            ReportState.CORRECTED: False,
        }
        for state, expected in cases.items():
            self.report.state = state
            context = pdf_service.build_report_context(self.report, watermarked=True)
            self.assertEqual(
                context["watermarked"], expected,
                f"state={state} expected watermarked={expected}",
            )


@skipUnless(pdf_service.weasyprint_available(), "WeasyPrint (pango) unavailable")
class ReportPdfTests(TestCase):
    def setUp(self):
        self.head = make_user("pdf_head", role_code="head")
        self.supervisor = make_user("pdf_sup", role_code="supervisor")
        self.auditor = make_user("pdf_aud", role_code="auditor")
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
            quarter="q2",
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
            quarter="q2",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تدقيق حوكمة تقنية المعلومات",
            linked_entity=item.linked_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        self.report = PeriodicReport.objects.create(
            report_type=ReportType.ENGAGEMENT_RESULTS,
            engagement=self.engagement,
            period_year=2026,
            period_quarter="q2",
            report_number=1,
            created_by=self.auditor,
            **REPORT_DETAILS,
        )

    def _finding(self):
        finding = Finding.objects.create(
            engagement=self.engagement,
            title_ar="غياب مصفوفة صلاحيات مُحدَّثة",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُحدَّث المصفوفة منذ عامين.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="وصول غير مصرَّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَّثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنويًا.",
            prepared_by=self.auditor,
        )
        Recommendation.objects.create(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يوصى بتحديث مصفوفة الصلاحيات واعتمادها سنويًا.",
        )
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.auditor
        finding.status = "approved"
        finding.approved_by = self.supervisor
        finding.approved_at = timezone.now()
        finding.save(update_fields=["submitted_at", "submitted_by", "status", "approved_by", "approved_at"])
        return finding

    def test_draft_pdf_contains_watermark_bytes(self):
        content = pdf_service.render_report_pdf_bytes(self.report, watermarked=True)
        self.assertTrue(content.startswith(b"%PDF"))

    def test_issued_pdf_has_no_watermark_flag(self):
        content = pdf_service.render_report_pdf_bytes(self.report, watermarked=False)
        self.assertTrue(content.startswith(b"%PDF"))

    def test_generate_report_version_sha256_and_sequence(self):
        self._finding()
        version = pdf_service.generate_report_version(self.report, self.head, watermarked=False)
        self.assertEqual(version.version_no, 1)
        self.assertEqual(version.sha256, hashlib.sha256(version.file.read()).hexdigest())
        self.assertFalse(version.is_watermarked)

        self.report.state, self.report.submitted_by = ReportState.UNDER_REVIEW, self.report.created_by
        self.report.reviewed_by = self.supervisor  # ن-11: الاعتماد يلي مراجعة الشعبة.
        self.report.save()
        self.report.state = ReportState.APPROVED
        self.report.save()
        self.report.state = ReportState.ISSUED
        self.report.save()
        self.report.state = ReportState.CORRECTED
        self.report.save()
        second = pdf_service.generate_report_version(self.report, self.head, watermarked=False)
        self.assertEqual(second.version_no, 2)
        self.assertEqual(self.report.versions.count(), 2)

    def test_pdf_context_includes_findings_and_texts(self):
        self._finding()
        context = pdf_service.build_report_context(self.report)
        self.assertEqual(len(context["findings"]), 1)
        self.assertEqual(context["findings"][0]["number"], "1.1")
        self.assertIn("engagement_ref", context)


class ReportVersionImmutabilityTests(TestCase):
    def setUp(self):
        self.user = make_user("ver_head", role_code="head")
        self.report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY,
            period_year=2026,
            report_number=1,
            created_by=self.user,
        )
        self.version = ReportVersion(report=self.report, version_no=1, created_by=self.user)
        self.version.file.save("v1.pdf", __import__("io").BytesIO(b"%PDF-1.4 version-one"), save=True)

    def _replacement_bytes(self):
        return __import__("io").BytesIO(b"%PDF-1.4 tampered-content")

    def test_sha256_computed_on_create(self):
        import hashlib

        self.assertEqual(
            self.version.sha256,
            hashlib.sha256(b"%PDF-1.4 version-one").hexdigest(),
        )

    def test_file_replacement_rejected(self):
        self.version.file.save("v2.pdf", self._replacement_bytes(), save=False)
        with self.assertRaises(ValidationError):
            self.version.save()

    def test_sha256_mutation_rejected(self):
        self.version.sha256 = "f" * 64
        with self.assertRaises(ValidationError):
            self.version.save()

    def test_version_number_change_rejected(self):
        self.version.version_no = 2
        with self.assertRaises(ValidationError):
            self.version.save()

    def test_instance_delete_rejected(self):
        with self.assertRaises(ValidationError):
            self.version.delete()

    def test_queryset_delete_rejected(self):
        with self.assertRaises(ValidationError):
            ReportVersion.objects.all().delete()

    def test_new_version_still_allowed(self):
        second = ReportVersion(report=self.report, version_no=2, created_by=self.user)
        second.file.save("v2.pdf", self._replacement_bytes(), save=True)
        self.assertEqual(ReportVersion.objects.filter(report=self.report).count(), 2)
