from datetime import date

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.universe.models import AuditableEntity
from apps.universe.models import PriorityFactor
from apps.universe.models import RiskAssessment
from tests.base import make_user


class AuditableEntityModelTests(TestCase):
    def setUp(self):
        self.user = make_user("creator")

    def test_code_generated_sequentially_and_unique(self):
        first = AuditableEntity.objects.create(name_ar="قسم المالية", entity_type="department", created_by=self.user)
        second = AuditableEntity.objects.create(name_ar="فرع الرافدين", entity_type="branch", created_by=self.user)
        self.assertEqual(first.code, "ENT-1")
        self.assertEqual(second.code, "ENT-2")

    def test_code_generation_skips_taken_numbers(self):
        AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department", created_by=self.user)
        entity = AuditableEntity(name_ar="قسم ب", entity_type="department", created_by=self.user)
        entity.code = "ENT-2"
        entity.save()
        third = AuditableEntity.objects.create(name_ar="قسم ج", entity_type="department", created_by=self.user)
        self.assertEqual(third.code, "ENT-3")

    def test_self_parent_rejected_by_clean(self):
        entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department", created_by=self.user)
        entity.parent = entity
        with self.assertRaises(ValidationError):
            entity.clean()

    def test_ancestor_cycle_rejected_by_clean(self):
        parent = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department", created_by=self.user)
        child = AuditableEntity.objects.create(
            name_ar="فرع ب", entity_type="branch", parent=parent, created_by=self.user
        )
        parent.parent = child
        with self.assertRaises(ValidationError):
            parent.clean()

    def test_delete_blocked_when_assessment_exists(self):
        entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department", created_by=self.user)
        RiskAssessment.objects.create(
            entity=entity,
            impact="high",
            likelihood="high",
            created_by=self.user,
        )
        with self.assertRaises(ValidationError):
            entity.delete()
        self.assertFalse(AuditableEntity.objects.get(pk=entity.pk).is_deleted)

    def test_delete_is_logical_when_no_assessment(self):
        entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department", created_by=self.user)
        entity.delete()
        refreshed = AuditableEntity.objects.get(pk=entity.pk)
        self.assertTrue(refreshed.is_deleted)

    def test_next_due_date_twelve_months_for_annual(self):
        entity = AuditableEntity.objects.create(
            name_ar="قسم أ",
            entity_type="department",
            last_audit_date=date(2026, 3, 15),
            created_by=self.user,
        )
        RiskAssessment.objects.create(entity=entity, impact="high", likelihood="medium", created_by=self.user)
        self.assertEqual(entity.next_due_date, date(2027, 3, 15))

    def test_next_due_date_eighteen_months_calendar_safe(self):
        entity = AuditableEntity.objects.create(
            name_ar="قسم أ",
            entity_type="department",
            last_audit_date=date(2026, 5, 31),
            created_by=self.user,
        )
        RiskAssessment.objects.create(entity=entity, impact="medium", likelihood="medium", created_by=self.user)
        self.assertEqual(entity.next_due_date, date(2027, 11, 30))

    def test_next_due_date_none_for_as_needed_and_without_assessment(self):
        as_needed = AuditableEntity.objects.create(
            name_ar="قسم أ",
            entity_type="department",
            last_audit_date=date(2026, 3, 15),
            created_by=self.user,
        )
        RiskAssessment.objects.create(entity=as_needed, impact="low", likelihood="low", created_by=self.user)
        self.assertIsNone(as_needed.next_due_date)
        without = AuditableEntity.objects.create(
            name_ar="قسم ب",
            entity_type="department",
            last_audit_date=date(2026, 3, 15),
            created_by=self.user,
        )
        self.assertIsNone(without.next_due_date)

    def test_current_assessment_returns_latest(self):
        entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department", created_by=self.user)
        older = RiskAssessment.objects.create(
            entity=entity,
            assessment_date=date(2025, 1, 1),
            impact="low",
            likelihood="low",
            created_by=self.user,
        )
        newer = RiskAssessment.objects.create(
            entity=entity,
            assessment_date=date(2026, 2, 1),
            impact="high",
            likelihood="high",
            created_by=self.user,
        )
        self.assertEqual(entity.current_assessment.pk, newer.pk)
        self.assertNotEqual(entity.current_assessment.pk, older.pk)


class RiskAssessmentModelTests(TestCase):
    def setUp(self):
        self.user = make_user("assessor")
        self.approver = make_user("supervisor1", role_code="supervisor")
        self.entity = AuditableEntity.objects.create(name_ar="قسم أ", entity_type="department", created_by=self.user)

    def test_defined_combination_stores_matrix_values(self):
        assessment = RiskAssessment.objects.create(
            entity=self.entity,
            impact="high",
            likelihood="high",
            created_by=self.user,
        )
        self.assertTrue(assessment.matrix_defined)
        self.assertEqual(assessment.inherent_risk_level, "high")
        self.assertEqual(assessment.risk_appetite, "low")
        self.assertEqual(assessment.audit_priority, "critical")
        self.assertEqual(assessment.frequency, "annual_mandatory")
        self.assertIsNone(assessment.proposed_level)

    def test_undefined_combination_stores_proposal_and_keeps_currents_empty(self):
        assessment = RiskAssessment.objects.create(
            entity=self.entity,
            impact="medium",
            likelihood="high",
            override_reason="تركيبة غير معرفة في خطة 2026",
            created_by=self.user,
        )
        self.assertFalse(assessment.matrix_defined)
        self.assertIsNone(assessment.inherent_risk_level)
        self.assertIsNone(assessment.audit_priority)
        self.assertEqual(assessment.proposed_level, "medium")
        self.assertEqual(assessment.proposed_priority, "medium")
        self.assertEqual(assessment.proposed_appetite, "medium")

    def test_override_reason_required_by_clean_for_undefined_combination(self):
        assessment = RiskAssessment(entity=self.entity, impact="medium", likelihood="high")
        with self.assertRaises(ValidationError):
            assessment.clean()
        defined = RiskAssessment(entity=self.entity, impact="high", likelihood="high")
        try:
            defined.clean()
        except ValidationError:
            self.fail("defined combination must not require override_reason")

    def test_saved_assessment_content_is_immutable(self):
        assessment = RiskAssessment.objects.create(
            entity=self.entity,
            impact="high",
            likelihood="high",
            created_by=self.user,
        )
        assessment.impact = "low"
        with self.assertRaises(ValidationError):
            assessment.save()
        assessment.refresh_from_db()
        self.assertEqual(assessment.impact, "high")

    def test_approval_allowed_once_only(self):
        assessment = RiskAssessment.objects.create(
            entity=self.entity,
            impact="medium",
            likelihood="high",
            override_reason="سبب موثّق",
            created_by=self.user,
        )
        self.assertIsNone(assessment.approved_at)
        assessment.approve(self.approver)
        self.assertEqual(assessment.approved_by, self.approver)
        self.assertIsNotNone(assessment.approved_at)
        with self.assertRaises(ValidationError):
            assessment.approve(self.approver)


class PriorityFactorSeedTests(TestCase):
    def test_seven_factors_seeded_by_migration(self):
        codes = set(PriorityFactor.objects.values_list("code", flat=True))
        self.assertEqual(
            codes,
            {
                "risk_level",
                "past_results",
                "size_nature",
                "regulatory_changes",
                "customer_complaints",
                "fraud_indicators",
                "operational_technical",
            },
        )
        for factor in PriorityFactor.objects.all():
            self.assertTrue(factor.name_ar)
            self.assertTrue(factor.name_en)
