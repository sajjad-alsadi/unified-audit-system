from datetime import date

from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.universe.models import AuditableEntity
from apps.universe.models import PriorityFactor
from apps.universe.models import RiskAssessment

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


def _assessment_data(**overrides):
    data = {
        "assessment_date": "2026-04-01",
        "impact": "high",
        "likelihood": "high",
        "override_reason": "",
        "factors_note": "ملاحظة",
    }
    data.update(overrides)
    return data


class AssessmentCreateTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("dept_head", "head")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")

    def test_auditor_cannot_create_assessment(self):
        make_user("plain_auditor", "auditor")
        _login(self.client, "plain_auditor")
        url = reverse("universe:assessment_create", args=[self.entity.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, _assessment_data()).status_code, 403)
        self.assertEqual(RiskAssessment.objects.count(), 0)

    def test_defined_combination_becomes_current_immediately(self):
        _login(self.client, "dept_head")
        response = self.client.post(
            reverse("universe:assessment_create", args=[self.entity.pk]), _assessment_data()
        )
        self.assertEqual(response.status_code, 302)
        assessment = RiskAssessment.objects.get()
        self.assertTrue(assessment.matrix_defined)
        self.assertEqual(assessment.inherent_risk_level, "high")
        self.assertEqual(assessment.audit_priority, "critical")
        self.assertEqual(assessment.frequency, "annual_mandatory")
        self.assertIsNone(assessment.approved_at)
        self.entity.refresh_from_db()
        self.assertEqual(self.entity.current_assessment.pk, assessment.pk)
        self.assertInAuditLog("risk_assessment_created", username="dept_head")

    def test_factors_saved_with_version(self):
        factor = PriorityFactor.objects.get(code="risk_level")
        _login(self.client, "dept_head")
        data = _assessment_data(factors=[str(factor.pk)])
        self.client.post(reverse("universe:assessment_create", args=[self.entity.pk]), data)
        assessment = RiskAssessment.objects.get()
        self.assertEqual(list(assessment.factors.values_list("code", flat=True)), ["risk_level"])

    def test_undefined_combination_without_reason_rejected(self):
        _login(self.client, "dept_head")
        data = _assessment_data(impact="medium", likelihood="high")
        response = self.client.post(reverse("universe:assessment_create", args=[self.entity.pk]), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "سبب الاقتراح إلزامي")
        self.assertEqual(RiskAssessment.objects.count(), 0)

    def test_undefined_combination_preview_shows_translated_labels(self):
        _login(self.client, "dept_head")
        data = _assessment_data(impact="medium", likelihood="high")
        response = self.client.post(reverse("universe:assessment_create", args=[self.entity.pk]), data)
        self.assertContains(response, "متوسط")
        self.assertContains(response, "متوسطة")

    def test_undefined_combination_with_reason_saved_as_pending_proposal(self):
        _login(self.client, "dept_head")
        data = _assessment_data(
            impact="medium",
            likelihood="high",
            override_reason="لا يوجد صف مطابق في مصفوفة 2026.",
        )
        response = self.client.post(reverse("universe:assessment_create", args=[self.entity.pk]), data)
        self.assertEqual(response.status_code, 302)
        assessment = RiskAssessment.objects.get()
        self.assertFalse(assessment.matrix_defined)
        self.assertEqual(assessment.proposed_level, "medium")
        self.assertIsNone(assessment.inherent_risk_level)
        self.assertIsNone(self.entity.current_assessment)
        self.assertInAuditLog("risk_assessment_created", username="dept_head")


class AssessmentApprovalTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.creator = make_user("plan_head", "head")
        self.other = make_user("branch_head", "head")
        self.entity = AuditableEntity.objects.create(name_ar="شعبة الرقابة", entity_type="department")
        self.assessment = RiskAssessment.objects.create(
            entity=self.entity,
            impact="medium",
            likelihood="high",
            override_reason="تركيبة غير معرفة بحاجة إلى تجاوز.",
            created_by=self.creator,
        )

    def test_approve_by_other_manager_makes_it_current(self):
        _login(self.client, "branch_head")
        response = self.client.post(
            reverse("universe:assessment_approve", args=[self.entity.pk, self.assessment.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.assessment.refresh_from_db()
        self.assertEqual(self.assessment.approved_by, self.other)
        self.assertIsNotNone(self.assessment.approved_at)
        self.assertEqual(self.entity.current_assessment.pk, self.assessment.pk)
        self.assertInAuditLog("risk_assessment_override_approved", username="branch_head")

    def test_creator_cannot_approve_own_assessment(self):
        _login(self.client, "plan_head")
        response = self.client.post(
            reverse("universe:assessment_approve", args=[self.entity.pk, self.assessment.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.assessment.refresh_from_db()
        self.assertIsNone(self.assessment.approved_at)
        self.assertIsNone(self.entity.current_assessment)

    def test_auditor_cannot_approve(self):
        make_user("plain_auditor", "auditor")
        _login(self.client, "plain_auditor")
        response = self.client.post(
            reverse("universe:assessment_approve", args=[self.entity.pk, self.assessment.pk])
        )
        self.assertEqual(response.status_code, 403)
        self.assessment.refresh_from_db()
        self.assertIsNone(self.assessment.approved_at)

    def test_defined_assessment_needs_no_approval(self):
        defined = RiskAssessment.objects.create(
            entity=self.entity,
            impact="high",
            likelihood="high",
            created_by=self.creator,
        )
        _login(self.client, "branch_head")
        response = self.client.post(reverse("universe:assessment_approve", args=[self.entity.pk, defined.pk]))
        self.assertEqual(response.status_code, 302)
        defined.refresh_from_db()
        self.assertIsNone(defined.approved_at)
        self.assertEqual(self.entity.current_assessment.pk, defined.pk)


class AssessmentHistoryTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        make_user("dept_head", "head")
        self.entity = AuditableEntity.objects.create(
            name_ar="إدارة العمليات",
            entity_type="department",
            last_audit_date=date(2026, 1, 1),
        )
        _login(self.client, "dept_head")

    def _post_assessment(self, **overrides):
        return self.client.post(
            reverse("universe:assessment_create", args=[self.entity.pk]), _assessment_data(**overrides)
        )

    def test_priority_change_between_versions_visible_with_reason(self):
        self._post_assessment(assessment_date="2025-01-01", impact="low", likelihood="low", factors_note="")
        self._post_assessment(
            assessment_date="2026-04-01", impact="high", likelihood="high", factors_note="تصاعد المخاطر"
        )
        self.assertEqual(RiskAssessment.objects.count(), 2)
        current = self.entity.current_assessment
        self.assertEqual(current.inherent_risk_level, "high")
        self.assertEqual(current.audit_priority, "critical")
        detail = self.client.get(reverse("universe:entity_detail", args=[self.entity.pk]))
        self.assertContains(detail, "تصاعد المخاطر")
        self.assertContains(detail, "2025/01/01")
        self.assertContains(detail, "2026/04/01")

    def test_pending_proposal_does_not_change_current_or_due_date(self):
        self._post_assessment(assessment_date="2026-03-01", impact="medium", likelihood="medium")
        self.entity.refresh_from_db()
        self.assertEqual(self.entity.current_assessment.frequency, "every_18_months")
        self.assertEqual(self.entity.next_due_date, date(2027, 7, 1))
        self._post_assessment(
            assessment_date="2026-04-01",
            impact="medium",
            likelihood="high",
            override_reason="اقتراح بانتظار مراجعة مسؤول الشعبة.",
        )
        self.entity.refresh_from_db()
        self.assertEqual(self.entity.current_assessment.impact, "medium")
        self.assertEqual(self.entity.current_assessment.likelihood, "medium")
        self.assertEqual(self.entity.next_due_date, date(2027, 7, 1))
        detail = self.client.get(reverse("universe:entity_detail", args=[self.entity.pk]))
        self.assertContains(detail, "اقتراح بانتظار الاعتماد")

    def test_latest_assessment_ordering_by_date(self):
        self._post_assessment(assessment_date="2026-01-01", impact="low", likelihood="low")
        self._post_assessment(assessment_date="2026-05-01", impact="low", likelihood="low")
        self.entity.refresh_from_db()
        current = self.entity.current_assessment
        self.assertEqual(current.assessment_date, date(2026, 5, 1))
        self.assertEqual(current.frequency, "as_needed")
        self.assertIsNone(self.entity.next_due_date)
