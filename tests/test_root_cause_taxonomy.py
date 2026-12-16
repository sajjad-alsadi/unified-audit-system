from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import translation

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.engagements.models import Engagement, EngagementMember, WorkProgram, WorkProgramProcedure, next_sequence
from apps.findings.models import Finding, Impact, Likelihood, RiskCategory, RootCauseCategory, Source
from apps.findings.services import repeat_counts
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.reports import importer
from apps.universe.models import AuditableEntity
from tests.base import BaseUserTestCase, make_user


class RootCauseTaxonomyBase(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("rc_head", "head")
        self.auditor = make_user("rc_auditor", "auditor")
        self.entity = AuditableEntity.objects.create(
            name_ar="قسم تقنية المعلومات", entity_type="department"
        )
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=self.entity,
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
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.head,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.head)
        self.procedure = WorkProgramProcedure.objects.create(
            work_program=program,
            sequence=1,
            description="مراجعة مصفوفة الصلاحيات",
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
            effect="وصول غير مصرَّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَّثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنوياً.",
            prepared_by=self.auditor,
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
        )
        params.update(overrides)
        return Finding.objects.create(**params)

    def create_recommendation(self, finding):
        from apps.findings.models import Recommendation

        return Recommendation.objects.create(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
        )

    def approve(self, finding):
        self.create_recommendation(finding)
        finding.submitted_at = finding.updated_at
        finding.submitted_by = self.auditor
        finding.status = "approved"
        finding.approved_by = self.head
        finding.approved_at = finding.updated_at
        finding.save(
            update_fields=["submitted_at", "submitted_by", "status", "approved_by", "approved_at"]
        )


class SeedTests(TestCase):
    def test_seed_categories_exist_with_bilingual_names(self):
        codes = set(RootCauseCategory.objects.values_list("code", flat=True))
        self.assertLessEqual(
            {"individuals", "procedures", "systems", "governance", "unclassified"}, codes
        )
        for code, ar, en in (
            ("individuals", "أفراد", "People"),
            ("procedures", "إجراءات", "Processes"),
            ("systems", "أنظمة", "Systems"),
            ("governance", "حوكمة", "Governance"),
            ("unclassified", "غير مصنف", "Unclassified"),
        ):
            category = RootCauseCategory.objects.get(code=code)
            self.assertEqual(category.name_ar, ar)
            self.assertEqual(category.name_en, en)

    def test_unclassified_not_active_for_selection(self):
        self.assertFalse(RootCauseCategory.objects.get(code="unclassified").is_active)
        for code in ("individuals", "procedures", "systems", "governance"):
            self.assertTrue(RootCauseCategory.objects.get(code=code).is_active)


class FindingClassificationTests(RootCauseTaxonomyBase):
    def test_create_without_category_rejected(self):
        with self.assertRaises(ValidationError):
            self.create_finding(root_cause_category=None)

    def test_create_with_unclassified_rejected(self):
        with self.assertRaises(ValidationError):
            self.create_finding(
                root_cause_category=RootCauseCategory.objects.get(code="unclassified")
            )

    def test_create_with_real_category_keeps_cause_text(self):
        finding = self.create_finding()
        self.assertEqual(finding.root_cause_category.code, "procedures")
        self.assertEqual(finding.cause, "لم تُحدَّث المصفوفة منذ عامين.")

    def test_historical_unclassified_allowed_on_update(self):
        finding = self.create_finding()
        self.create_recommendation(finding)
        Finding.objects.filter(pk=finding.pk).update(
            root_cause_category=RootCauseCategory.objects.get(code="unclassified")
        )
        finding.refresh_from_db()
        finding.submitted_at = finding.updated_at
        finding.submitted_by = self.auditor
        finding.status = "approved"
        finding.approved_by = self.head
        finding.approved_at = finding.updated_at
        finding.save(
            update_fields=["submitted_at", "submitted_by", "status", "approved_by", "approved_at"]
        )
        finding.refresh_from_db()
        self.assertEqual(finding.root_cause_category.code, "unclassified")

    def test_update_back_to_unclassified_rejected(self):
        finding = self.create_finding()
        finding.root_cause_category = RootCauseCategory.objects.get(code="unclassified")
        with self.assertRaises(ValidationError):
            finding.save()

    def test_repeat_chain_still_rejected(self):
        first = self.create_finding()
        self.approve(first)
        repeat = self.create_finding(
            title_ar="تكرار أول",
            root_cause_category=RootCauseCategory.objects.get(code="systems"),
        )
        Finding.objects.filter(pk=repeat.pk).update(is_repeat=True, previous_finding=first)
        with self.assertRaises(ValidationError):
            self.create_finding(
                is_repeat=True,
                previous_finding=repeat,
                root_cause_category=RootCauseCategory.objects.get(code="governance"),
            )


class RepeatCountsTests(RootCauseTaxonomyBase):
    def test_repeat_counts_formula_per_entity_and_category(self):
        base = self.create_finding()
        self.approve(base)
        repeat = self.create_finding(
            title_ar="تكرار غياب المصفوفة",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
        )
        Finding.objects.filter(pk=repeat.pk).update(
            is_repeat=True, previous_finding=base
        )
        self.create_finding(title_ar="ملاحظة أنظمة", root_cause_category=RootCauseCategory.objects.get(code="systems"))
        stats = repeat_counts(linked_entity_id=self.entity.pk)
        self.assertEqual(len(stats), 2)
        by_code = {row["root_cause_category_code"]: row for row in stats}
        self.assertEqual(by_code["procedures"]["total"], 2)
        self.assertEqual(by_code["procedures"]["repeat_count"], 1)
        self.assertEqual(by_code["procedures"]["repeat_rate"], 50)
        self.assertEqual(by_code["systems"]["total"], 1)
        self.assertEqual(by_code["systems"]["repeat_count"], 0)
        self.assertEqual(by_code["systems"]["repeat_rate"], 0)

    def test_repeat_counts_exclude_deleted(self):
        finding = self.create_finding()
        finding.archive(self.auditor)
        self.assertEqual(repeat_counts(linked_entity_id=self.entity.pk), [])

    def test_repeat_counts_isolated_by_entity(self):
        self.create_finding()
        other = AuditableEntity.objects.create(name_ar="إدارة أخرى", entity_type="department")
        self.assertEqual(repeat_counts(linked_entity_id=other.pk), [])


class ImportClassificationTests(RootCauseTaxonomyBase):
    def _csv_path(self, rows):
        import csv
        import tempfile
        from pathlib import Path

        handle = tempfile.NamedTemporaryFile(
            mode="w", suffix=".csv", delete=False, encoding="utf-8", newline=""
        )
        writer = csv.writer(handle)
        writer.writerow([label for _, label in importer.TEMPLATE_COLUMNS])
        writer.writerows(rows)
        handle.close()
        return Path(handle.name)

    def _valid_row(self, category="procedures"):
        row = [
            self.engagement.engagement_number,
            "1",
            "ملاحظة تاريخية مستوردة",
            "الواقع",
            "السبب",
            "الأثر",
            "التوصية",
            "operating_deficiency",
            "likely",
            "high",
            "internal_audit",
            "infosec",
            "closed",
            "2025-02-01",
            "2025-06-01",
            "no",
        ]
        return row + [category]

    def test_missing_category_rejected(self):
        path = self._csv_path([self._valid_row()[:-1]])
        try:
            parsed = importer.parse_file(path.open("rb"))
        finally:
            path.unlink()
        self.assertEqual(len(parsed[0]["errors"]), 1)
        self.assertIn("تصنيف السبب الجذري", parsed[0]["errors"][0])

    def test_unknown_category_rejected(self):
        path = self._csv_path([self._valid_row(category="unclassified")])
        try:
            parsed = importer.parse_file(path.open("rb"))
        finally:
            path.unlink()
        self.assertEqual(len(parsed[0]["errors"]), 1)

    def test_valid_category_assigned_on_commit(self):
        path = self._csv_path([self._valid_row(category="governance")])
        try:
            batch, parsed = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        self.assertEqual(batch.rows_failed, 0)
        created, _ = importer.commit_batch(batch, self.head)
        self.assertEqual(created, 1)
        finding = Finding.objects.get(engagement=self.engagement, finding_number="1")
        self.assertEqual(finding.root_cause_category.code, "governance")

    def test_template_includes_category_column(self):
        self.assertIn("root_cause_category", [key for key, _ in importer.TEMPLATE_COLUMNS])


class FormClassificationTests(RootCauseTaxonomyBase):
    def test_form_requires_real_category(self):
        from apps.findings.forms import FindingForm

        form = FindingForm(
            data={
                "workpaper": "",
                "title_ar": "عنوان",
                "title_en": "",
                "finding_type": "design_deficiency",
                "likelihood": "likely",
                "impact": "high",
                "source": "internal_audit",
                "risk_category": "infosec",
                "cause": "سبب",
                "effect": "أثر",
                "statement": "واقع",
                "recommendation_summary": "توصية",
                "root_cause_category": "",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("root_cause_category", form.errors)

    def test_form_unclassified_choice_excluded(self):
        from apps.findings.forms import FindingForm

        queryset = FindingForm().fields["root_cause_category"].queryset
        self.assertNotIn(
            RootCauseCategory.objects.get(code="unclassified"), queryset
        )

    def test_edit_of_unclassified_requires_real_category(self):
        from apps.findings.forms import FindingForm

        finding = self.create_finding()
        Finding.objects.filter(pk=finding.pk).update(
            root_cause_category=RootCauseCategory.objects.get(code="unclassified")
        )
        finding.refresh_from_db()
        form = FindingForm(
            data={
                "workpaper": "",
                "title_ar": finding.title_ar,
                "title_en": "",
                "finding_type": "design_deficiency",
                "likelihood": "likely",
                "impact": "high",
                "source": "internal_audit",
                "risk_category": "infosec",
                "cause": finding.cause,
                "effect": finding.effect,
                "statement": finding.statement,
                "recommendation_summary": finding.recommendation_summary,
                "root_cause_category": RootCauseCategory.objects.get(code="unclassified").pk,
            },
            instance=finding,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("root_cause_category", form.errors)

    def test_display_names_bilingual(self):
        category = RootCauseCategory.objects.get(code="governance")
        with translation.override("ar"):
            self.assertEqual(str(category), "حوكمة")
        with translation.override("en"):
            self.assertEqual(category.display_name("en"), "Governance")
