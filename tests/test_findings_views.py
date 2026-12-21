import threading
import time

from django.db import connection
from django.db import transaction
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.auditlog.service import record

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.engagements.models import next_sequence
from apps.findings.models import Finding
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import RootCauseCategory
from apps.findings.models import Source
from apps.findings.models import Status
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity
from apps.workpapers.models import Workpaper

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class FindingFixtureMixin:
    def setUp(self):
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.other_supervisor = make_user("planner2", "supervisor", division="it_payment_systems")
        self.auditor = make_user("auditor1", "auditor")
        self.auditor2 = make_user("auditor2", "auditor")
        self.auditor3 = make_user("auditor3", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.sysadmin = make_user("sysadmin1", "sysadmin")
        self.auditee = make_user("auditee1", "auditee")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        # get_or_create لا get: نهاية TransactionTestCase سابق على PostgreSQL (AdvanceConcurrencyTests) تفرّغ الجداول فتمحو ما زرعته الهجرات؛
        # المثال نفسه مطبَّق على root_cause أدناه
        self.reference, _ = MandatoryReference.objects.get_or_create(
            code="iso_27001", defaults={"name_ar": "ISO 27001", "name_en": "ISO 27001"}
        )
        self.root_cause, _ = RootCauseCategory.objects.get_or_create(
            code="procedures",
            defaults={"name_ar": "إجراءات", "name_en": "Processes"},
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
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor2)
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

    def _create_data(self, **extra):
        data = {
            "title_ar": "غياب مصفوفة صلاحيات مُحدَّثة",
            "finding_type": "design_deficiency",
            "likelihood": Likelihood.LIKELY,
            "impact": Impact.HIGH,
            "source": Source.INTERNAL_AUDIT,
            "risk_category": RiskCategory.INFOSEC,
            "cause": "لم تُحدَّث المصفوفة منذ عامين.",
            "root_cause_category": self.root_cause.pk,
            "effect": "وصول غير مصرَّح به إلى الأنظمة الحساسة.",
            "statement": "لا توجد مصفوفة صلاحيات معتمدة ومُحدَّثة.",
            "recommendation_summary": "تحديث المصفوفة واعتمادها سنوياً.",
        }
        data.update(extra)
        return data

    def _create_finding(self, username="auditor1", **extra):
        _login(self.client, username)
        data = self._create_data(**extra)
        response = self.client.post(
            reverse("findings:finding_create", args=[self.engagement.pk]), data
        )
        self.assertEqual(response.status_code, 302)
        return Finding.objects.get(title_ar=data["title_ar"])

    def _approved_finding(self, username="auditor1", approver="planner"):
        finding = self._create_finding(username)
        Recommendation.objects.create(finding=finding, title_ar="تحديث المصفوفة", text_ar="يوصى بتحديث المصفوفة سنوياً.")
        _login(self.client, username)
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        _login(self.client, approver)
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        return finding


class FindingViewTests(FindingFixtureMixin, BaseUserTestCase):
    def test_member_creates_draft_with_audit_log(self):
        finding = self._create_finding()
        self.assertEqual(finding.status, Status.DRAFT)
        self.assertEqual(finding.prepared_by, self.auditor)
        self.assertEqual(finding.engagement, self.engagement)
        self.assertEqual(finding.finding_number, f"{self.engagement.engagement_number}.1")
        self.assertInAuditLog("finding_created", username="auditor1")

    def test_sequential_numbers_within_engagement(self):
        first = self._create_finding()
        second = self._create_finding(username="auditor2", title_ar="غياب توثيق التغييرات")
        self.assertEqual(first.finding_number, f"{self.engagement.engagement_number}.1")
        self.assertEqual(second.finding_number, f"{self.engagement.engagement_number}.2")

    def test_create_requires_team_membership(self):
        _login(self.client, "auditor3")
        self.client.post(reverse("findings:finding_create", args=[self.engagement.pk]), self._create_data())
        self.assertFalse(Finding.objects.exists())

    def test_create_requires_finding_write_permission(self):
        _login(self.client, "watcher")
        response = self.client.post(
            reverse("findings:finding_create", args=[self.engagement.pk]), self._create_data()
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Finding.objects.exists())

    def test_head_creates_without_membership(self):
        finding = self._create_finding(username="chief")
        self.assertEqual(finding.prepared_by, self.head)

    def test_create_rejected_in_terminal_engagement(self):
        self.engagement.status = "cancelled"
        self.engagement.cancelled_reason = "أُلغيت المهمة في الاختبار."
        self.engagement.save()
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_create", args=[self.engagement.pk]), self._create_data())
        self.assertFalse(Finding.objects.exists())

    def test_optional_workpaper_link(self):
        finding = self._create_finding(workpaper=self.workpaper.pk)
        self.assertEqual(finding.workpaper, self.workpaper)

    def test_edit_draft_by_writer_only(self):
        finding = self._create_finding()
        _login(self.client, "auditor2")
        self.client.post(
            reverse("findings:finding_edit", args=[finding.pk]), self._create_data(title_ar="عنوان معدَّل")
        )
        self.assertEqual(Finding.objects.get(pk=finding.pk).title_ar, "غياب مصفوفة صلاحيات مُحدَّثة")
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_edit", args=[finding.pk]), self._create_data(title_ar="عنوان معدَّل"))
        self.assertEqual(Finding.objects.get(pk=finding.pk).title_ar, "عنوان معدَّل")
        self.assertInAuditLog("finding_updated", username="auditor1")

    def test_edit_rejected_after_approval(self):
        finding = self._approved_finding()
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_edit", args=[finding.pk]), self._create_data(title_ar="عنوان معدَّل"))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.APPROVED)
        self.assertEqual(finding.title_ar, "غياب مصفوفة صلاحيات مُحدَّثة")

    def test_submit_by_writer_only_with_audit_log(self):
        finding = self._create_finding()
        _login(self.client, "auditor2")
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        self.assertFalse(AuditEvent.objects.filter(event_code="finding_submitted").exists())
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        self.assertInAuditLog("finding_submitted", username="auditor1")

    def test_approve_by_finding_approver(self):
        finding = self._create_finding()
        Recommendation.objects.create(finding=finding, title_ar="تحديث المصفوفة", text_ar="يوصى بتحديث المصفوفة سنوياً.")
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        _login(self.client, "planner")
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.APPROVED)
        self.assertEqual(finding.approved_by, self.supervisor)
        self.assertEqual(finding.recommendations.first().status, Status.APPROVED)
        self.assertInAuditLog("finding_approved", username="planner")

    def test_approve_without_prior_submission_rejected(self):
        finding = self._create_finding()
        Recommendation.objects.create(finding=finding, title_ar="تحديث المصفوفة", text_ar="يُوصى بتحديث المصفوفة سنوياً.")
        _login(self.client, "planner")
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.DRAFT)
        self.assertIsNone(finding.approved_by)
        self.assertFalse(AuditEvent.objects.filter(event_code="finding_approved").exists())

    def test_submit_records_submitted_by_and_at(self):
        finding = self._create_finding()
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertIsNotNone(finding.submitted_at)
        self.assertEqual(finding.submitted_by, self.auditor)
        self.assertEqual(finding.status, Status.DRAFT)

    def test_return_clears_submission_and_reapprove_requires_resubmit(self):
        finding = self._approved_finding()
        _login(self.client, "planner")
        self.client.post(
            reverse("findings:finding_return", args=[finding.pk]), {"return_reason": "النص يحتاج توسيعاً."}
        )
        finding.refresh_from_db()
        self.assertIsNone(finding.submitted_at)
        self.assertIsNone(finding.submitted_by)
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.DRAFT)

    def test_approve_in_terminal_engagement_rejected(self):
        finding = self._create_finding()
        Recommendation.objects.create(finding=finding, title_ar="تحديث المصفوفة", text_ar="يُوصى بتحديث المصفوفة سنوياً.")
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        self.engagement.status = "cancelled"
        self.engagement.cancelled_reason = "إلغاء في الاختبار."
        self.engagement.save(update_fields=["status", "cancelled_reason"])
        _login(self.client, "planner")
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.DRAFT)

    def test_approve_requires_active_recommendation(self):
        finding = self._create_finding()
        _login(self.client, "planner")
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.DRAFT)

    def test_approve_with_only_deleted_recommendation_rejected(self):
        finding = self._create_finding()
        recommendation = Recommendation.objects.create(
            finding=finding, title_ar="تحديث المصفوفة", text_ar="يوصى بتحديث المصفوفة سنوياً."
        )
        recommendation.archive(self.auditor)
        _login(self.client, "planner")
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.DRAFT)

    def test_writer_cannot_approve_own(self):
        finding = self._create_finding(username="planner")
        Recommendation.objects.create(finding=finding, title_ar="تحديث المصفوفة", text_ar="يوصى بتحديث المصفوفة سنوياً.")
        _login(self.client, "planner")
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.DRAFT)

    def test_return_requires_reason(self):
        finding = self._approved_finding()
        _login(self.client, "planner")
        self.client.post(reverse("findings:finding_return", args=[finding.pk]), {"return_reason": ""})
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.APPROVED)

    def test_return_then_reapprove_syncs_recommendations(self):
        finding = self._approved_finding()
        _login(self.client, "planner")
        self.client.post(
            reverse("findings:finding_return", args=[finding.pk]), {"return_reason": "النص يحتاج توسيعاً."}
        )
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.DRAFT)
        self.assertEqual(finding.recommendations.first().status, Status.DRAFT)
        self.assertInAuditLog("finding_returned", username="planner")
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        _login(self.client, "planner")
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.APPROVED)
        self.assertEqual(finding.recommendations.first().status, Status.APPROVED)

    def test_archive_by_writer_in_draft_only(self):
        finding = self._create_finding()
        _login(self.client, "auditor2")
        self.client.post(reverse("findings:finding_archive", args=[finding.pk]))
        self.assertFalse(Finding.objects.get(pk=finding.pk).is_deleted)
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_archive", args=[finding.pk]))
        self.assertTrue(Finding.objects.get(pk=finding.pk).is_deleted)
        self.assertInAuditLog("finding_archived", username="auditor1")
        response = self.client.get(reverse("findings:finding_detail", args=[finding.pk]))
        self.assertEqual(response.status_code, 404)

    def test_visibility_head_auditor_and_viewer(self):
        finding = self._create_finding()
        for username in ("chief", "auditor3", "watcher"):
            _login(self.client, username)
            response = self.client.get(reverse("findings:finding_detail", args=[finding.pk]))
            self.assertEqual(response.status_code, 200, username)

    def test_visibility_supervisor_scope(self):
        finding = self._create_finding()
        _login(self.client, "planner2")
        response = self.client.get(reverse("findings:finding_detail", args=[finding.pk]))
        self.assertEqual(response.status_code, 404)
        self.other_supervisor.division = "financial_audit"
        self.other_supervisor.save()
        _login(self.client, "planner2")
        response = self.client.get(reverse("findings:finding_detail", args=[finding.pk]))
        self.assertEqual(response.status_code, 200)

    def test_no_access_for_sysadmin_and_auditee(self):
        finding = self._create_finding()
        for username in ("sysadmin1", "auditee1"):
            _login(self.client, username)
            response = self.client.get(reverse("findings:finding_detail", args=[finding.pk]))
            self.assertIn(response.status_code, {403, 404})


class RecommendationAndDecisionViewTests(FindingViewTests):
    def _recommendation(self, finding):
        return Recommendation.objects.create(
            finding=finding, title_ar="تحديث المصفوفة", text_ar="يوصى بتحديث المصفوفة سنوياً."
        )

    def test_recommendation_add_by_writer_with_audit_log(self):
        finding = self._create_finding()
        _login(self.client, "auditor1")
        response = self.client.post(
            reverse("findings:recommendation_create", args=[finding.pk]),
            {"title_ar": "تحديث المصفوفة", "text_ar": "يوصى بتحديث المصفوفة سنوياً."},
        )
        self.assertEqual(response.status_code, 302)
        recommendation = finding.recommendations.get(title_ar="تحديث المصفوفة")
        self.assertEqual(recommendation.status, Status.DRAFT)
        self.assertEqual(recommendation.classification, finding.classification)
        self.assertInAuditLog("recommendation_created", username="auditor1")

    def test_recommendation_add_rejected_for_non_member(self):
        finding = self._create_finding()
        _login(self.client, "auditor3")
        self.client.post(
            reverse("findings:recommendation_create", args=[finding.pk]),
            {"title_ar": "تحديث المصفوفة", "text_ar": "يوصى بتحديث المصفوفة سنوياً."},
        )
        self.assertFalse(Recommendation.objects.exists())

    def test_recommendation_add_requires_title_and_text(self):
        finding = self._create_finding()
        _login(self.client, "auditor1")
        self.client.post(
            reverse("findings:recommendation_create", args=[finding.pk]),
            {"title_ar": " ", "text_ar": ""},
        )
        self.assertFalse(Recommendation.objects.exists())

    def test_recommendation_edit_by_writer_only(self):
        finding = self._create_finding()
        recommendation = self._recommendation(finding)
        _login(self.client, "auditor2")
        self.client.post(
            reverse("findings:recommendation_edit", args=[finding.pk, recommendation.pk]),
            {"title_ar": "عنوان معدَّل", "text_ar": "نص معدَّل."},
        )
        self.assertEqual(Recommendation.objects.get(pk=recommendation.pk).title_ar, "تحديث المصفوفة")
        _login(self.client, "auditor1")
        self.client.post(
            reverse("findings:recommendation_edit", args=[finding.pk, recommendation.pk]),
            {"title_ar": "عنوان معدَّل", "text_ar": "نص معدَّل."},
        )
        recommendation.refresh_from_db()
        self.assertEqual(recommendation.title_ar, "عنوان معدَّل")
        self.assertInAuditLog("recommendation_updated", username="auditor1")

    def test_recommendation_archive_by_writer_in_draft(self):
        finding = self._create_finding()
        recommendation = self._recommendation(finding)
        _login(self.client, "auditor2")
        self.client.post(reverse("findings:recommendation_archive", args=[finding.pk, recommendation.pk]))
        self.assertFalse(Recommendation.objects.get(pk=recommendation.pk).is_deleted)
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:recommendation_archive", args=[finding.pk, recommendation.pk]))
        self.assertTrue(Recommendation.objects.get(pk=recommendation.pk).is_deleted)
        self.assertInAuditLog("recommendation_archived", username="auditor1")

    def test_recommendation_rejected_after_approval(self):
        finding = self._approved_finding()
        _login(self.client, "auditor1")
        self.client.post(
            reverse("findings:recommendation_create", args=[finding.pk]),
            {"title_ar": "توصية لاحقة", "text_ar": "نص التوصية اللاحقة."},
        )
        self.assertFalse(finding.recommendations.filter(title_ar="توصية لاحقة").exists())

    def test_materiality_override_by_head_with_reason(self):
        finding = self._create_finding(likelihood=Likelihood.RARE, impact=Impact.MINOR)
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"is_material": "on", "materiality_override_reason": "أثر تراكمي مع ملاحظات سابقة."},
        )
        finding.refresh_from_db()
        self.assertTrue(finding.is_material)
        self.assertEqual(finding.materiality_overridden_by, self.head)
        self.assertEqual(finding.materiality_override_reason, "أثر تراكمي مع ملاحظات سابقة.")
        self.assertInAuditLog("finding_materiality_overridden", username="chief")

    def test_materiality_override_requires_reason(self):
        finding = self._create_finding(likelihood=Likelihood.RARE, impact=Impact.MINOR)
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"is_material": "on", "materiality_override_reason": ""},
        )
        finding.refresh_from_db()
        self.assertFalse(finding.is_material)

    def test_materiality_override_rejected_for_non_head(self):
        finding = self._create_finding(likelihood=Likelihood.RARE, impact=Impact.MINOR)
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"is_material": "on", "materiality_override_reason": "سبب."},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Finding.objects.get(pk=finding.pk).is_material)

    def test_materiality_override_rejected_for_auto_material_severity(self):
        finding = self._create_finding()
        self.assertIn(finding.severity, {Status.APPROVED, "high", "critical"})
        _login(self.client, "chief")
        response = self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"is_material": "on", "materiality_override_reason": "سبب."},
        )
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        self.assertFalse(finding.materiality_override_reason)

    def test_materiality_unmark_clears_override(self):
        finding = self._create_finding(likelihood=Likelihood.RARE, impact=Impact.MINOR)
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"is_material": "on", "materiality_override_reason": "أثر تراكمي."},
        )
        self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"materiality_override_reason": "أثر تراكمي."},
        )
        finding.refresh_from_db()
        self.assertFalse(finding.is_material)
        self.assertEqual(finding.materiality_override_reason, "")
        self.assertIsNone(finding.materiality_overridden_by)

    def test_tolerance_breach_set_by_head_only(self):
        finding = self._create_finding()
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_tolerance", args=[finding.pk]),
            {"tolerance_breach": "on", "reason": "تجاوز الـ 50 ألف دولار."},
        )
        self.assertEqual(response.status_code, 403)
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_tolerance", args=[finding.pk]),
            {"tolerance_breach": "on", "reason": "تجاوز الـ 50 ألف دولار."},
        )
        finding.refresh_from_db()
        self.assertTrue(finding.tolerance_breach)
        self.assertTrue(finding.regulatory_hold)
        self.assertInAuditLog("finding_tolerance_breach_changed", username="chief")

    def test_tolerance_breach_lift_by_head(self):
        finding = self._create_finding()
        Finding.objects.filter(pk=finding.pk).update(
            tolerance_breach=True, regulatory_hold=True
        )
        finding.refresh_from_db()
        self.assertTrue(finding.tolerance_breach)
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_tolerance", args=[finding.pk]),
            {"reason": "بعد مراجعة الأثر الفعلي."},
        )
        finding.refresh_from_db()
        self.assertFalse(finding.tolerance_breach)
        self.assertInAuditLog("finding_tolerance_breach_changed", username="chief")

    def test_tolerance_no_change_rejected(self):
        finding = self._create_finding()
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_tolerance", args=[finding.pk]),
            {"reason": "بلا تغيير."},
        )
        self.assertFalse(AuditEvent.objects.filter(event_code="finding_tolerance_breach_changed").exists())

    def test_hold_lift_by_head_persists_for_regulatory_source(self):
        finding = self._create_finding(source=Source.REGULATORY_REPORT)
        self.assertTrue(finding.regulatory_hold)
        _login(self.client, "chief")
        self.client.post(reverse("findings:finding_hold_lift", args=[finding.pk]), {"reason": "انتهت المتطلبات الرقابية."})
        finding.refresh_from_db()
        self.assertFalse(finding.regulatory_hold)
        self.assertEqual(finding.regulatory_hold_lifted_by, self.head)
        self.assertInAuditLog("finding_regulatory_hold_lifted", username="chief")

    def test_hold_lift_requires_existing_hold(self):
        finding = self._create_finding()
        self.assertFalse(finding.regulatory_hold)
        _login(self.client, "chief")
        self.client.post(reverse("findings:finding_hold_lift", args=[finding.pk]))
        self.assertFalse(AuditEvent.objects.filter(event_code="finding_regulatory_hold_lifted").exists())


class EngagementFindingsTabTests(FindingViewTests):
    def _detail(self):
        return self.client.get(reverse("engagements:engagement_detail", args=[self.engagement.pk]), {"tab": "findings"})

    def test_tab_lists_findings_with_counts_and_writer(self):
        self._create_finding()
        self._create_finding(username="auditor2", title_ar="ضعف في الترخيص")
        Recommendation.objects.create(finding=Finding.objects.get(title_ar="ضعف في الترخيص"), title_ar="ت", text_ar="ن")
        _login(self.client, "chief")
        response = self._detail()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "الملاحظات")
        self.assertContains(response, "مسودة: 2")
        self.assertContains(response, "ضعف في الترخيص")
        self.assertContains(response, "auditor1")
        self.assertContains(response, "auditor2")

    def test_new_finding_button_for_member_and_head(self):
        self._create_finding()
        _login(self.client, "auditor1")
        self.assertContains(self._detail(), "ملاحظة جديدة")
        _login(self.client, "chief")
        self.assertContains(self._detail(), "ملاحظة جديدة")

    def test_no_button_outside_write_scope(self):
        self._create_finding()
        _login(self.client, "auditor3")
        response = self._detail()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "مسودة: 1")
        self.assertNotContains(response, "ملاحظة جديدة")
        _login(self.client, "watcher")
        response = self._detail()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "مسودة: 1")
        self.assertNotContains(response, "ملاحظة جديدة")

    def test_empty_state_without_findings(self):
        _login(self.client, "chief")
        self.assertContains(self._detail(), "لا ملاحظات بعد.")

    def test_no_access_for_sysadmin(self):
        _login(self.client, "sysadmin1")
        self.assertEqual(self._detail().status_code, 403)


class FindingConcurrencyTests(FindingFixtureMixin, TransactionTestCase):
    def test_double_approve_records_single_event(self):
        finding = self._create_finding()
        Recommendation.objects.create(finding=finding, title_ar="تحديث المصفوفة", text_ar="يُوصى بتحديث المصفوفة سنوياً.")
        _login(self.client, "auditor1")
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        approver = User.objects.get(username="planner")

        if connection.vendor != "sqlite":
            started = threading.Event()

            def lock_and_approve():
                try:
                    with transaction.atomic():
                        locked = Finding.objects.select_for_update().get(pk=finding.pk)
                        locked.submitted_at = timezone.now()
                        locked.status = Status.APPROVED
                        locked.approved_by = approver
                        locked.approved_at = timezone.now()
                        locked.save(update_fields=["status", "approved_by", "approved_at"])
                        record(
                            "finding_approved",
                            actor=approver,
                            object_type="Finding",
                            object_id=locked.pk,
                        )
                        started.set()
                        time.sleep(1.0)
                finally:
                    connection.close()

            thread = threading.Thread(target=lock_and_approve)
            thread.start()
            self.assertTrue(started.wait(5))

        _login(self.client, "chief")
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        if connection.vendor != "sqlite":
            thread.join(10)

        finding.refresh_from_db()
        final_approver = "planner" if connection.vendor != "sqlite" else "chief"
        self.assertEqual(finding.status, Status.APPROVED)
        self.assertEqual(finding.approved_by.username, final_approver)
        events = AuditEvent.objects.filter(
            event_code="finding_approved",
            object_id=str(finding.pk),
            username_snapshot=final_approver,
        )
        self.assertEqual(events.count(), 1)
