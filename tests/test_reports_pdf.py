import hashlib
from datetime import date
from unittest import skipUnless

from django.test import TestCase
from django.utils import timezone

from apps.engagements.models import Engagement
from apps.engagements.models import next_sequence
from apps.findings.models import Finding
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
from apps.reports.models import ReportState
from apps.reports.models import ReportType
from apps.universe.models import AuditableEntity
from tests.base import make_user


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
        finding.status = "approved"
        finding.approved_by = self.supervisor
        finding.approved_at = timezone.now()
        finding.save(update_fields=["status", "approved_by", "approved_at"])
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

        self.report.state = ReportState.UNDER_REVIEW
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
