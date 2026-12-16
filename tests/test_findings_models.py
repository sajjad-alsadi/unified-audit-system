from datetime import date

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.engagements.models import next_sequence
from apps.findings.models import RISK_CATEGORY_APPETITE
from apps.findings.models import RISK_SEVERITY_MATRIX
from apps.findings.models import STANDARD_CLOSURE_DAYS
from apps.findings.models import RootCauseCategory
from apps.findings.models import allow_historical_import
from apps.findings.models import Finding
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import Severity
from apps.findings.models import Source
from apps.findings.models import Status
from apps.findings.models import compute_severity
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity
from apps.workpapers.models import Workpaper

from tests.base import BaseUserTestCase
from tests.base import make_user


def matrix_cells():
    for likelihood, row in RISK_SEVERITY_MATRIX.items():
        for impact, severity in row.items():
            yield likelihood, impact, severity


class FindingModelTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.entity = AuditableEntity.objects.create(
            name_ar="قسم تقنية المعلومات", entity_type="department"
        )
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(
            year=2026, title_ar="الخطة السنوية", created_by=self.head
        )
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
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
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        self.procedure = WorkProgramProcedure.objects.create(
            work_program=program,
            sequence=1,
            description="مراجعة مصفوفة الصلاحيات",
        )
        self.workpaper = Workpaper.objects.create(
            procedure=self.procedure,
            title_ar="ورقة عمل مراجعة الصلاحيات",
            prepared_by=self.auditor,
        )

    def create_finding(self, **overrides):
        params = dict(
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
            recommendation_summary="تحديث المصفوفة واعتمادها سنوياً.",
            prepared_by=self.auditor,
        )
        params.update(overrides)
        return Finding.objects.create(**params)

    def create_recommendation(self, finding, **overrides):
        params = dict(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
        )
        params.update(overrides)
        return Recommendation.objects.create(**params)

    def test_severity_matrix_all_25_cells(self):
        for likelihood, impact, severity in matrix_cells():
            with self.subTest(likelihood=likelihood, impact=impact):
                self.assertEqual(compute_severity(likelihood, impact), severity)
                self.assertEqual(RISK_SEVERITY_MATRIX[likelihood][impact], severity)

    def test_severity_computed_automatically_with_materiality(self):
        finding = self.create_finding(likelihood=Likelihood.CONFIRMED, impact=Impact.SEVERE)
        self.assertEqual(finding.severity, Severity.CRITICAL)
        self.assertTrue(finding.is_material)
        self.assertEqual(finding.standard_closure_days, STANDARD_CLOSURE_DAYS[Severity.CRITICAL])
        self.assertEqual(finding.standard_closure_days, 30)

    def test_materiality_not_forced_for_low_severity(self):
        finding = self.create_finding(likelihood=Likelihood.RARE, impact=Impact.MINOR)
        self.assertEqual(finding.severity, Severity.VERY_LOW)
        self.assertFalse(finding.is_material)
        self.assertEqual(finding.standard_closure_days, 90)

    def test_appetite_level_derived_from_risk_category(self):
        finding = self.create_finding()
        self.assertEqual(
            finding.appetite_level, RISK_CATEGORY_APPETITE[RiskCategory.INFOSEC]
        )

    def test_severity_recomputed_on_update(self):
        finding = self.create_finding(likelihood=Likelihood.RARE, impact=Impact.NEGLIGIBLE)
        self.assertEqual(finding.severity, Severity.VERY_LOW)
        finding.likelihood = Likelihood.CONFIRMED
        finding.impact = Impact.SEVERE
        finding.save()
        finding.refresh_from_db()
        self.assertEqual(finding.severity, Severity.CRITICAL)
        self.assertTrue(finding.is_material)
        self.assertEqual(finding.standard_closure_days, 30)

    def test_finding_number_sequential_and_unique_per_engagement(self):
        first = self.create_finding()
        second = self.create_finding(title_ar="غياب سجل الوصول")
        self.assertEqual(first.finding_number, f"{self.engagement.engagement_number}.1")
        self.assertEqual(second.finding_number, f"{self.engagement.engagement_number}.2")
        self.assertNotEqual(first.finding_number, second.finding_number)

    def test_regulatory_hold_automatic_for_regulatory_source(self):
        finding = self.create_finding(source=Source.REGULATORY_REPORT)
        self.assertTrue(finding.regulatory_hold)

    def test_regulatory_hold_automatic_for_tolerance_breach(self):
        finding = self.create_finding(tolerance_breach=True)
        self.assertTrue(finding.regulatory_hold)

    def test_no_regulatory_hold_for_internal_audit(self):
        finding = self.create_finding()
        self.assertFalse(finding.regulatory_hold)

    def test_creation_only_in_draft_status(self):
        with self.assertRaises(ValidationError):
            self.create_finding(status=Status.APPROVED)

    def test_creation_blocked_in_terminal_engagement(self):
        self.engagement.status = "cancelled"
        self.engagement.cancelled_reason = "أُلغيت المهمة في الاختبار."
        self.engagement.save()
        with self.assertRaises(ValidationError):
            self.create_finding()

    def test_optional_workpaper_link(self):
        linked = self.create_finding(workpaper=self.workpaper)
        unlinked = self.create_finding(title_ar="غياب توثيق التغييرات")
        self.assertEqual(linked.workpaper, self.workpaper)
        self.assertIsNone(unlinked.workpaper)

    def test_no_hard_delete(self):
        finding = self.create_finding()
        with self.assertRaises(ValidationError):
            finding.delete()
        self.assertTrue(Finding.objects.filter(pk=finding.pk).exists())

    def test_approval_requires_approver_and_time(self):
        finding = self.create_finding()
        self.create_recommendation(finding=finding)
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.head
        finding.status = Status.APPROVED
        with self.assertRaises(ValidationError):
            finding.save()

    def test_approval_then_return_without_reason_rejected(self):
        finding = self.create_finding()
        self.create_recommendation(finding=finding)
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.head
        finding.status = Status.APPROVED
        finding.approved_by = self.head
        finding.approved_at = timezone.now()
        finding.save()
        finding.status = Status.DRAFT
        with self.assertRaises(ValidationError):
            finding.save()

    def test_return_with_reason_then_reapprove(self):
        finding = self.create_finding()
        self.create_recommendation(finding=finding)
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.head
        finding.status = Status.APPROVED
        finding.approved_by = self.head
        finding.approved_at = timezone.now()
        finding.save()
        finding.status = Status.DRAFT
        finding.return_reason = "السبب الجذري يحتاج توسيعاً."
        finding.save()
        self.assertEqual(finding.status, Status.DRAFT)
        finding.return_reason = ""
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.head
        finding.status = Status.APPROVED
        finding.approved_by = self.head
        finding.approved_at = timezone.now()
        finding.save()
        self.assertEqual(finding.status, Status.APPROVED)

    def test_manual_materiality_without_reason_rejected(self):
        finding = self.create_finding(likelihood=Likelihood.RARE, impact=Impact.MINOR)
        finding.is_material = True
        with self.assertRaises(ValidationError):
            finding.save()

    def test_manual_materiality_with_reason_and_approver(self):
        finding = self.create_finding(likelihood=Likelihood.RARE, impact=Impact.MINOR)
        finding.is_material = True
        finding.materiality_override_reason = "أثر تراكمي مع ملاحظات سابقة."
        finding.materiality_overridden_by = self.head
        finding.materiality_overridden_at = timezone.now()
        finding.save()
        finding.refresh_from_db()
        self.assertTrue(finding.is_material)

    def test_archive_only_by_author_in_draft(self):
        finding = self.create_finding()
        with self.assertRaises(ValidationError):
            finding.archive(self.head)
        self.assertFalse(Finding.objects.get(pk=finding.pk).is_deleted)
        finding.archive(self.auditor)
        self.assertTrue(Finding.objects.get(pk=finding.pk).is_deleted)

    def test_archive_rejected_after_approval(self):
        finding = self.create_finding()
        self.create_recommendation(finding=finding)
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.head
        finding.status = Status.APPROVED
        finding.approved_by = self.head
        finding.approved_at = timezone.now()
        finding.save()
        with self.assertRaises(ValidationError):
            finding.archive(self.auditor)

    def test_recommendation_requires_title_and_text(self):
        finding = self.create_finding()
        recommendation = Recommendation(finding=finding, title_ar=" ", text_ar="")
        with self.assertRaises(ValidationError):
            recommendation.clean()

    def test_approval_requires_active_recommendation(self):
        finding = self.create_finding()
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.head
        finding.status = Status.APPROVED
        finding.approved_by = self.head
        finding.approved_at = timezone.now()
        with self.assertRaises(ValidationError):
            finding.save()

    def test_approval_with_only_deleted_recommendation_rejected(self):
        finding = self.create_finding()
        recommendation = self.create_recommendation(finding=finding)
        recommendation.archive(self.auditor)
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.head
        finding.status = Status.APPROVED
        finding.approved_by = self.head
        finding.approved_at = timezone.now()
        with self.assertRaises(ValidationError):
            finding.save()

    def test_approval_with_active_recommendation_succeeds(self):
        finding = self.create_finding()
        recommendation = self.create_recommendation(finding=finding)
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.head
        finding.status = Status.APPROVED
        finding.approved_by = self.head
        finding.approved_at = timezone.now()
        finding.save()
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.APPROVED)
        recommendation.refresh_from_db()
        self.assertEqual(recommendation.status, Status.APPROVED)

    def test_recommendation_status_syncs_on_return(self):
        finding = self.create_finding()
        recommendation = self.create_recommendation(finding=finding)
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.head
        finding.status = Status.APPROVED
        finding.approved_by = self.head
        finding.approved_at = timezone.now()
        finding.save()
        finding.status = Status.DRAFT
        finding.return_reason = "النص يحتاج توسيعاً."
        finding.save()
        recommendation.refresh_from_db()
        self.assertEqual(recommendation.status, Status.DRAFT)

    def test_recommendation_inherits_classification_and_circulation(self):
        finding = self.create_finding()
        recommendation = self.create_recommendation(finding=finding)
        self.assertEqual(recommendation.classification, finding.classification)
        self.assertEqual(recommendation.circulation_scope, finding.circulation_scope)

    def test_recommendation_archive_only_by_finding_author_in_draft(self):
        finding = self.create_finding()
        recommendation = self.create_recommendation(finding=finding)
        with self.assertRaises(ValidationError):
            recommendation.archive(self.head)
        self.assertFalse(Recommendation.objects.get(pk=recommendation.pk).is_deleted)
        recommendation.archive(self.auditor)
        self.assertTrue(Recommendation.objects.get(pk=recommendation.pk).is_deleted)

    def test_recommendation_archive_rejected_after_approval(self):
        finding = self.create_finding()
        recommendation = self.create_recommendation(finding=finding)
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.head
        finding.status = Status.APPROVED
        finding.approved_by = self.head
        finding.approved_at = timezone.now()
        finding.save()
        with self.assertRaises(ValidationError):
            recommendation.archive(self.auditor)

    def test_recommendation_no_hard_delete(self):
        finding = self.create_finding()
        recommendation = self.create_recommendation(finding=finding)
        with self.assertRaises(ValidationError):
            recommendation.delete()
        self.assertTrue(Recommendation.objects.filter(pk=recommendation.pk).exists())
    def test_regulatory_hold_lift_persists_for_regulatory_source(self):
        finding = self.create_finding(source=Source.REGULATORY_REPORT)
        self.assertTrue(finding.regulatory_hold)
        finding.regulatory_hold = False
        finding.regulatory_hold_lifted_by = self.head
        finding.regulatory_hold_lifted_at = timezone.now()
        finding.save()
        finding.refresh_from_db()
        self.assertFalse(finding.regulatory_hold)

    def test_tolerance_breach_re_set_reholds_after_lift(self):
        finding = self.create_finding(tolerance_breach=True)
        finding.regulatory_hold = False
        finding.regulatory_hold_lifted_by = self.head
        finding.regulatory_hold_lifted_at = timezone.now()
        finding.save()
        finding.regulatory_hold_lifted_at = None
        finding.regulatory_hold_lifted_by = None
        finding.save()
        finding.refresh_from_db()
        self.assertTrue(finding.regulatory_hold)

    def test_historical_import_stamp_rejected_on_create_outside_importer(self):
        with self.assertRaises(ValidationError):
            self.create_finding(historically_imported=True)

    def test_historical_import_stamp_rejected_on_update_outside_importer(self):
        finding = self.create_finding()
        finding.historically_imported = True
        with self.assertRaises(ValidationError):
            finding.save()
        finding.refresh_from_db()
        self.assertFalse(finding.historically_imported)

    def test_historical_import_stamp_allowed_within_importer_context(self):
        finding = self.create_finding()
        finding.historically_imported = True
        with allow_historical_import():
            finding.save()
        finding.refresh_from_db()
        self.assertTrue(finding.historically_imported)

    def test_historical_import_stamp_clearing_allowed_outside_importer(self):
        with allow_historical_import():
            finding = self.create_finding(historically_imported=True)
        finding.historically_imported = False
        finding.save()
        finding.refresh_from_db()
        self.assertFalse(finding.historically_imported)
