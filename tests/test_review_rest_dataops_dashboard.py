"""إصلاحات المراجعة (الجولة الباقية) — محور dataops: لوحة المؤشرات والبحث العام.

م-35: مؤشرات لوحة عميل التدقيق من نطاقه فقط، وعميل بلا جهة لا يرى أعداداً.
ن-46: البحث لا يعيد خططاً محذوفة، ونطاق لوحة مسؤول الشعبة متسق، ومستخدم بلا دور لا يرى لوحة «مطّلع».
"""

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core.dashboard import dashboard_context
from apps.engagements.models import Engagement, EngagementMember, WorkProgram, WorkProgramProcedure, next_sequence
from apps.findings.models import FollowupRound, FollowupRoundStatus, Recommendation
from apps.findings.models import Status as FindingStatus
from apps.planning.models import AnnualPlan
from apps.workpapers.models import Status as WorkpaperStatus
from apps.workpapers.models import Workpaper

from tests.base import make_user
from tests.test_role_dashboard import DashboardWidgetsTests, _login, _make_finding


class _Base(DashboardWidgetsTests):
    """يعيد استخدام إعداد DashboardWidgetsTests دون تكرار اختباراته."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for name in list(vars(DashboardWidgetsTests)):
            if name.startswith("test_") and name not in vars(cls):
                setattr(cls, name, None)


class AuditeeDashboardScopeTests(_Base):
    def test_auditee_counts_exclude_unsent_findings(self):
        # self.finding: مسودة متأخرة الاستحقاق في جهة العميل لم تُرسل إليه بعد
        self._own_finding(closure_due_date=timezone.localdate() - timedelta(days=5))
        sent = _make_finding(self.engagement, "ملاحظة قيد المعالجة", self.auditor)
        type(sent).objects.filter(pk=sent.pk).update(status=FindingStatus.IN_TREATMENT)
        context = dashboard_context(self.auditee)
        self.assertEqual(context["findings_in_treatment"], 1)
        self.assertEqual(context["findings_overdue"], 0)

    def test_auditee_without_entity_sees_zero_counts(self):
        orphan_engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q4",
            plan_item=self.item,
            division="financial_audit",
            title_ar="مهمة بلا جهة",
            linked_entity=None,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=10,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        ) if Engagement._meta.get_field("linked_entity").null else None
        orphan = make_user("orphan_client", "auditee")
        if orphan_engagement is not None:
            finding = _make_finding(orphan_engagement, "ملاحظة مهمة بلا جهة", self.auditor)
            type(finding).objects.filter(pk=finding.pk).update(status=FindingStatus.AWAITING_RESPONSE)
            recommendation = Recommendation.objects.create(finding=finding, title_ar="توصية", text_ar="نص.")
            FollowupRound.objects.create(
                recommendation=recommendation, status=FollowupRoundStatus.IN_PROGRESS, created_by=self.auditor
            )
        context = dashboard_context(orphan)
        self.assertEqual(context["findings_awaiting"], 0)
        self.assertEqual(context["findings_overdue"], 0)
        self.assertEqual(context["findings_in_treatment"], 0)
        self.assertEqual(context["rounds_in_progress"], 0)


class SupervisorDashboardScopeTests(_Base):
    def test_supervisor_cards_scoped_like_alerts_and_next_steps(self):
        other_supervisor = make_user("planner2", "supervisor")
        foreign = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q3",
            plan_item=self.item2,
            division="financial_audit",
            title_ar="مهمة شعبة أخرى",
            linked_entity=self.other_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=10,
            lead_supervisor=other_supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        program = WorkProgram.objects.create(engagement=foreign, created_by=self.head)
        procedure = WorkProgramProcedure.objects.create(work_program=program, sequence=1, description="إجراء")
        paper = Workpaper.objects.create(
            procedure=procedure, title_ar="ورقة خارج النطاق", prepared_by=self.auditor,
            created_by=self.auditor, updated_by=self.auditor,
        )
        Workpaper.objects.filter(pk=paper.pk).update(status=WorkpaperStatus.SUBMITTED_FOR_REVIEW)
        context = dashboard_context(self.supervisor)
        self.assertEqual(context["papers_pending"], 0)


class NoRoleDashboardTests(_Base):
    def test_user_without_role_gets_no_viewer_counts(self):
        user = User.objects.create_user(
            username="norole", email="norole@alsaqi.iq", full_name="norole", password="x" * 20, role=None
        )
        context = dashboard_context(user)
        self.assertNotEqual(context["role"], "viewer")
        self.assertNotIn("findings_open", context)
        self.assertEqual(context["alerts"], [])
        self.assertEqual(sum(bar["count"] for bar in context["chart_bars"]), 0)

    def test_user_without_role_dashboard_page_renders(self):
        from tests.base import TEST_PASSWORD

        User.objects.create_user(
            username="norole2", email="norole2@alsaqi.iq", full_name="norole2", password=TEST_PASSWORD, role=None
        )
        _login(self.client, "norole2")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "ملاحظة ضمن النطاق")


class GlobalSearchTests(_Base):
    def test_search_excludes_deleted_plans(self):
        plan = AnnualPlan.objects.create(year=2031, title_ar="خطة محذوفة للبحث", created_by=self.head)
        AnnualPlan.objects.filter(pk=plan.pk).update(is_deleted=True)
        _login(self.client, "chief")
        response = self.client.get(reverse("core:search"), {"q": "خطة محذوفة"})
        self.assertNotContains(response, reverse("planning:plan_detail", args=[plan.pk]))
        response = self.client.get(reverse("core:search"), {"q": "2031"})
        self.assertNotContains(response, reverse("planning:plan_detail", args=[plan.pk]))

    def test_results_tables_have_headers(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("core:search"), {"q": "مهمة"})
        content = response.content.decode()
        self.assertIn("<thead>", content)
        self.assertIn('scope="col"', content)

    def test_engagement_and_finding_titles_follow_language(self):
        from django.utils import translation

        Engagement.objects.filter(pk=self.engagement.pk).update(title_en="First engagement EN")
        _login(self.client, "chief")
        with translation.override("en"):
            response = self.client.get(reverse("core:search"), {"q": "مهمة أولى"}, HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(response, "First engagement EN")

    def test_results_are_ordered(self):
        later = AnnualPlan.objects.create(year=2028, title_ar="خطة ترتيب ب", created_by=self.head)
        earlier = AnnualPlan.objects.create(year=2027, title_ar="خطة ترتيب أ", created_by=self.head)
        _login(self.client, "chief")
        response = self.client.get(reverse("core:search"), {"q": "خطة ترتيب"})
        plans = [group for group in response.context["groups"] if group["kind"] == "plan"][0]["rows"]
        self.assertEqual([plan.pk for plan in plans], [later.pk, earlier.pk])
