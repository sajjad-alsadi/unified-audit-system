"""اختبارات إصلاحات جولة الملاحظات المتبقية لمحور مهام التدقيق (engagements)."""

from django.urls import reverse
from django.utils import timezone

from apps.engagements.access import can_write_engagement, role_code
from apps.engagements.models import Engagement, EngagementMember, EngagementStatus, IndependenceDeclaration
from apps.findings.models import Recommendation
from apps.reports.models import PeriodicReport
from apps.universe.models import AuditableEntity

from tests.base import BaseUserTestCase, make_user
from tests import test_engagements_views as base_module
from tests.test_engagements_views import _login
from tests.test_findings_views import FindingFixtureMixin
from tests.test_findings_views import _login as _findings_login


class RestEngagementTests(base_module.EngagementViewTests):
    """يرث إعداد اختبارات واجهات المهام دون إعادة تشغيل اختباراتها (تُشغَّل في وحدتها)."""

    def test_complete_requires_issued_engagement_report(self):
        """م-18: لا تكتمل المهمة دون تقرير نتائج صادر، فلا يبدأ عداد الاحتفاظ مبكراً."""
        engagement = self._engagement()
        Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.REPORTING)
        _login(self.client, "chief")
        self.client.post(reverse("engagements:engagement_complete", args=[engagement.pk]))
        engagement.refresh_from_db()
        self.assertEqual(engagement.status, EngagementStatus.REPORTING)
        self.assertIsNone(engagement.completed_at)
        PeriodicReport.objects.create(
            report_type="engagement_results",
            engagement=engagement,
            period_year=2026,
            report_number=1,
            state="issued",
            created_by=self.supervisor,
        )
        self.client.post(reverse("engagements:engagement_complete", args=[engagement.pk]))
        engagement.refresh_from_db()
        self.assertEqual(engagement.status, EngagementStatus.COMPLETED)
        self.assertIsNotNone(engagement.completed_at)

    def test_start_rejected_from_under_review(self):
        """م-19: العودة من المراجعة إلى التنفيذ عبر إعادة الفتح بسببها، لا عبر «البدء»."""
        engagement = self._engagement()
        Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.UNDER_REVIEW)
        _login(self.client, "planner")
        self.client.post(reverse("engagements:engagement_start", args=[engagement.pk]))
        engagement.refresh_from_db()
        self.assertEqual(engagement.status, EngagementStatus.UNDER_REVIEW)

    def test_declaration_rejected_after_closure(self):
        """م-20: لا يوقَّع إقرار الاستقلالية على مهمة مغلقة."""
        engagement = self._engagement()
        EngagementMember.objects.create(engagement=engagement, user=self.auditor, assigned_by=self.supervisor)
        Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.COMPLETED)
        _login(self.client, "auditor1")
        self.client.post(reverse("engagements:declaration_sign", args=[engagement.pk]), {"confirm": "on"})
        self.assertFalse(IndependenceDeclaration.objects.exists())

    def test_creator_becomes_lead_member(self):
        """م-20: المشرف الرئيسي عضو تلقائياً فتشمله بوابة الإقرار قبل البدء."""
        _login(self.client, "planner")
        self.client.post(reverse("engagements:engagement_create"), self._scheduled_post_data())
        engagement = Engagement.objects.get(title_ar="مهمة تدقيق حوكمة تقنية المعلومات")
        member = EngagementMember.objects.get(engagement=engagement, user=self.supervisor)
        self.assertEqual(member.role_in_team, EngagementMember.TeamRole.LEAD_SUPERVISOR)
        self.assertInAuditLog("engagement_member_assigned", username="planner")

    def test_member_added_after_start_needs_declaration_to_write(self):
        """م-20: العضو المُسند بعد بدء التنفيذ لا يكتب قبل توقيع إقراره."""
        engagement = self._engagement()
        started = timezone.now() - timezone.timedelta(days=1)
        Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.IN_PROGRESS, started_at=started)
        engagement.refresh_from_db()
        member = EngagementMember.objects.create(engagement=engagement, user=self.auditor, assigned_by=self.supervisor)
        self.assertFalse(can_write_engagement(self.auditor, engagement))
        IndependenceDeclaration.objects.create(
            engagement=engagement,
            member=member,
            declaration_text="إقرار",
            no_conflict_confirmed=True,
            declared_by=self.auditor,
        )
        self.assertTrue(can_write_engagement(self.auditor, engagement))

    def test_unscheduled_rejects_inactive_entity_and_far_year(self):
        """ن-34: لا ربط بكيان معطَّل ولا سنة خارج النطاق المعقول."""
        inactive = AuditableEntity.objects.create(name_ar="كيان معطَّل", entity_type="department", is_active=False)
        _login(self.client, "chief")
        data = self._unscheduled_post_data()
        data["linked_entity"] = str(inactive.id)
        self.client.post(reverse("engagements:engagement_create"), data)
        self.assertFalse(Engagement.objects.exists())
        data = self._unscheduled_post_data()
        data["engagement_year"] = "2099"
        self.client.post(reverse("engagements:engagement_create"), data)
        self.assertFalse(Engagement.objects.exists())

    def test_entity_with_open_engagement_cannot_be_deactivated(self):
        """ن-34: تعطيل الكيان يفحص المهام المفتوحة المرتبطة به."""
        self._engagement()
        _login(self.client, "chief")
        self.client.post(reverse("universe:entity_toggle_active", args=[self.entity.pk]))
        self.entity.refresh_from_db()
        self.assertTrue(self.entity.is_active)

    def test_role_code_safe_for_user_without_role(self):
        """ن-35: مستخدم بلا دور لا يعطي خطأ 500 في فحوص الأدوار."""
        user = make_user("noroler", "auditor")
        user.role = None
        self.assertEqual(role_code(user), "")


    def test_completion_derives_entity_last_audit_date(self):
        """ن-31: اكتمال المهمة يحدّث تاريخ آخر تدقيق للجهة."""
        engagement = self._engagement()
        Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.REPORTING)
        PeriodicReport.objects.create(
            report_type="engagement_results",
            engagement=engagement,
            period_year=2026,
            report_number=2,
            state="issued",
            created_by=self.supervisor,
        )
        _login(self.client, "chief")
        self.client.post(reverse("engagements:engagement_complete", args=[engagement.pk]))
        self.entity.refresh_from_db()
        self.assertEqual(self.entity.last_audit_date, timezone.localdate())

    def test_future_assessment_rejected_and_not_current(self):
        """ن-31: تقييم بتاريخ مستقبلي مرفوض، ولا يصير «الحالي» إن وُجد."""
        from django.core.exceptions import ValidationError

        from apps.universe.models import RiskAssessment

        future = timezone.localdate() + timezone.timedelta(days=10)
        assessment = RiskAssessment(entity=self.entity, assessment_date=future, impact="high", likelihood="high")
        with self.assertRaises(ValidationError):
            assessment.full_clean()
        current = RiskAssessment.objects.create(entity=self.entity, impact="high", likelihood="high")
        RiskAssessment.objects.create(entity=self.entity, assessment_date=future, impact="low", likelihood="low")
        self.assertEqual(self.entity.current_assessment, current)


    def test_entity_code_collision_retried_instead_of_500(self):
        """ن-29: تصادم رمز الكيان عند الإنشاء المتزامن يُعاد توليده لا خطأ 500."""
        from unittest.mock import patch

        taken = self.entity.code
        _login(self.client, "chief")
        with patch.object(AuditableEntity, "_next_code", side_effect=[taken, "ENT-990"]):
            response = self.client.post(
                reverse("universe:entity_create"),
                {"name_ar": "كيان جديد", "entity_type": "department"},
            )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AuditableEntity.objects.filter(code="ENT-990", name_ar="كيان جديد").exists())


for _name in [name for name in vars(base_module.EngagementViewTests) if name.startswith("test_")]:
    if _name not in vars(RestEngagementTests):
        setattr(RestEngagementTests, _name, None)


class DistinctCountTests(FindingFixtureMixin, BaseUserTestCase):
    """ن-32: نطاق مسؤول الشعبة (ضمّ الأعضاء) لا يضخّم عدد التوصيات في تبويب الملاحظات."""

    def test_recommendation_count_not_inflated_for_supervisor(self):
        finding = self._create_finding()
        Recommendation.objects.create(finding=finding, title_ar="توصية", text_ar="نص التوصية.")
        self.assertGreaterEqual(self.engagement.members.count(), 2)
        self.supervisor.division = self.engagement.division
        self.supervisor.save(update_fields=["division"])
        _findings_login(self.client, "planner")
        response = self.client.get(reverse("engagements:engagement_detail", args=[self.engagement.pk]) + "?tab=findings")
        rows = response.context["findings_rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].recommendation_count, 1)

