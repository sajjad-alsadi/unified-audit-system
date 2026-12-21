from datetime import datetime
from datetime import timedelta
import uuid

from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import next_sequence
from apps.findings.models import Finding, RootCauseCategory
from apps.findings.models import FollowupRound
from apps.findings.models import FollowupRoundStatus
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.findings.models import Status as FindingStatus
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.planning.models import PlanStatus
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.tasks.models import Task
from apps.universe.models import AuditableEntity
from apps.workpapers.models import Status as WorkpaperStatus
from apps.workpapers.models import Workpaper

from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    from django.contrib.auth import get_user_model
    from tests.base import TEST_PASSWORD

    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = get_user_model().objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class RoleDashboardTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.sysadmin = make_user("sysroot", "sysadmin")
        self.entity = AuditableEntity.objects.create(name_ar="شعبة التسويات", entity_type="department")
        self.auditee = make_user("client1", "auditee", entity=self.entity)
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(
            year=2026,
            title_ar="الخطة السنوية",
            created_by=self.head,
        )
        AnnualPlan.objects.filter(pk=plan.pk).update(status=PlanStatus.EFFECTIVE)
        plan.refresh_from_db()
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق التسويات",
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
            title_ar="مهمة تدقيق التسويات",
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        Engagement.objects.filter(pk=self.engagement.pk).update(status="in_progress")
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        self.finding = Finding.objects.create(
            engagement=self.engagement,
            title_ar="غياب مطابقة أرصدة دورية",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُنفَّذ المطابقة في موعدها.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="عدم اكتشاف الفروقات في حينها.",
            statement="توجد فروقات غير مُسوَّاة.",
            recommendation_summary="تنفيذ المطابقة دوريًا.",
            prepared_by=self.auditor,
        )
        Finding.objects.filter(pk=self.finding.pk).update(
            status=FindingStatus.AWAITING_RESPONSE,
            approved_at=timezone.now() - timedelta(days=60),
            closure_due_date=timezone.localdate() - timedelta(days=5),
        )
        self.finding.refresh_from_db()
        self.recommendation = Recommendation.objects.create(
            finding=self.finding,
            title_ar="توصية مطابقة",
            text_ar="يُوصى بتنفيذ المطابقة دوريًا.",
        )
        FollowupRound.objects.create(
            recommendation=self.recommendation,
            status=FollowupRoundStatus.IN_PROGRESS,
            created_by=self.auditor,
        )
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.head)
        procedure = WorkProgramProcedure.objects.create(
            work_program=program, sequence=1, description="مراجعة سياسات الوصول"
        )
        pending_paper = Workpaper.objects.create(
            procedure=procedure,
            title_ar="ورقة بانتظار الاعتماد",
            prepared_by=self.auditor,
            created_by=self.auditor,
            updated_by=self.auditor,
        )
        Workpaper.objects.filter(pk=pending_paper.pk).update(status=WorkpaperStatus.SUBMITTED_FOR_REVIEW)
        returned_paper = Workpaper.objects.create(
            procedure=procedure,
            title_ar="ورقة معادة للتعديل",
            prepared_by=self.auditor,
            created_by=self.auditor,
            updated_by=self.auditor,
        )
        Workpaper.objects.filter(pk=returned_paper.pk).update(
            status=WorkpaperStatus.RETURNED_FOR_REVISION, return_reason="نواقص توثيق."
        )
        Task.objects.create(
            engagement=self.engagement,
            title_ar="مراجعة مصفوفة الصلاحيات",
            assignee=self.auditor,
            assigned_by=self.supervisor,
            due_date=timezone.localdate() - timedelta(days=3),
            actual_hours=5,
            created_by=self.supervisor,
            updated_by=self.supervisor,
        )
        AuditEvent.objects.create(
            id=uuid.uuid4(),
            event_code="login_success",
            username_snapshot="auditor1",
            ip_address="10.0.0.8",
        )

    def test_head_dashboard(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تنفيذ الخطة السنوية")
        self.assertContains(response, "مهام في مرحلة التقرير")
        self.assertContains(response, "ملاحظات متأخرة الإغلاق")
        self.assertNotContains(response, "ساعات العمل المسجلة")
        self.assertNotContains(response, "أحداث التدقيق (24 ساعة)")

    def test_supervisor_dashboard(self):
        _login(self.client, "planner")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "أوراق بانتظار الاعتماد")
        self.assertContains(response, "مهام تستحق خلال 7 أيام")
        self.assertNotContains(response, "مهام في مرحلة التقرير")
        self.assertNotContains(response, "ملاحظات بانتظار ردّنا")

    def test_auditor_dashboard(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ساعات العمل المسجلة")
        self.assertContains(response, "مهامي المتأخرة")
        self.assertContains(response, "أوراق معادة إليّ للتعديل")
        self.assertNotContains(response, "تنفيذ الخطة السنوية")
        self.assertNotContains(response, "أوراق بانتظار الاعتماد")

    def test_auditee_dashboard(self):
        _login(self.client, "client1")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ملاحظات بانتظار ردّنا")
        self.assertContains(response, "جولات متابعة جارية")
        self.assertNotContains(response, "تنفيذ الخطة السنوية")
        self.assertNotContains(response, "ساعات العمل المسجلة")

    def test_viewer_dashboard(self):
        _login(self.client, "watcher")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "إجمالي المهام")
        self.assertContains(response, "ملاحظات مفتوحة")
        self.assertNotContains(response, "أوراق بانتظار الاعتماد")
        self.assertNotContains(response, "حسابات موقوفة")

    def test_sysadmin_dashboard(self):
        _login(self.client, "sysroot")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "مستخدمون نشطون")
        self.assertContains(response, "أحداث التدقيق (24 ساعة)")
        self.assertNotContains(response, "تنفيذ الخطة السنوية")
        self.assertNotContains(response, "ملاحظات بانتظار ردّنا")


def _make_finding(engagement, title_ar, prepared_by):
    finding = Finding.objects.create(
        engagement=engagement,
        title_ar=title_ar,
        finding_type="design_deficiency",
        likelihood=Likelihood.LIKELY,
        impact=Impact.HIGH,
        source=Source.INTERNAL_AUDIT,
        risk_category=RiskCategory.INFOSEC,
        cause="سبب.",
        root_cause_category=RootCauseCategory.objects.get(code="procedures"),
        effect="أثر.",
        statement="بيان.",
        recommendation_summary="توصية.",
        prepared_by=prepared_by,
    )
    return finding


class DashboardWidgetsTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.entity = AuditableEntity.objects.create(name_ar="شعبة الأولى", entity_type="department")
        self.other_entity = AuditableEntity.objects.create(name_ar="شعبة ثانية", entity_type="department")
        self.auditee = make_user("client1", "auditee", entity=self.entity)
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        AnnualPlan.objects.filter(pk=plan.pk).update(status=PlanStatus.EFFECTIVE)
        plan.refresh_from_db()
        self.item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق أول",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=80,
            created_by=self.head,
            updated_by=self.head,
        )
        self.item2 = PlanItem.objects.create(
            annual_plan=plan,
            sequence=2,
            activity_name="تدقيق ثانٍ",
            quarter="q3",
            linked_entity=self.other_entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=80,
            created_by=self.head,
            updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=self.item,
            division="financial_audit",
            title_ar="مهمة أولى",
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=80,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        self.other_engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q3",
            plan_item=self.item2,
            division="financial_audit",
            title_ar="مهمة ثانية",
            linked_entity=self.other_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=80,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        self.finding = _make_finding(self.engagement, "ملاحظة ضمن النطاق", self.auditor)

    def _own_finding(self, **update):
        Finding.objects.filter(pk=self.finding.pk).update(**update)
        self.finding.refresh_from_db()

    def test_head_chart_counts_and_overdue_alert(self):
        from apps.core.dashboard import dashboard_context

        self._own_finding(
            status=FindingStatus.AWAITING_RESPONSE,
            approved_at=timezone.now() - timedelta(days=60),
            closure_due_date=timezone.localdate() - timedelta(days=5),
        )
        context = dashboard_context(self.head)
        self.assertEqual(len(context["chart_bars"]), 6)
        self.assertEqual(context["chart_bars"][-1]["count"], 1)
        self.assertTrue(all(bar["pct"] in {4, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100} for bar in context["chart_bars"]))
        self.assertEqual(context["alerts"][0]["kind"], "overdue_finding")
        self.assertEqual(context["alerts"][0]["tone"], "danger")

    def test_monthly_buckets_separate_months(self):
        from apps.core.dashboard import dashboard_context

        past = _make_finding(self.engagement, "ملاحظة الشهر الماضي", self.auditor)
        first_of_month = timezone.localdate().replace(day=1)
        last_month = first_of_month - timedelta(days=1)
        past_mid = timezone.make_aware(datetime(last_month.year, last_month.month, 15))
        Finding.objects.filter(pk=past.pk).update(opened_at=past_mid)
        context = dashboard_context(self.head)
        self.assertEqual(context["chart_bars"][-1]["count"], 1)
        self.assertGreaterEqual(context["chart_bars"][-2]["count"], 1)

    def test_auditee_scope_limited_to_own_entity_and_sent_statuses(self):
        from apps.core.dashboard import dashboard_context

        _make_finding(self.other_engagement, "ملاحظة كيان آخر", self.auditor)
        unsent = _make_finding(self.engagement, "ملاحظة مُعتمدة غير مُرسلة", self.auditor)
        Finding.objects.filter(pk=unsent.pk).update(
            status=FindingStatus.APPROVED,
            approved_by=self.head,
            approved_at=timezone.now() - timedelta(days=60),
            closure_due_date=timezone.localdate() - timedelta(days=5),
        )
        Finding.objects.filter(pk=self.finding.pk).update(status=FindingStatus.SENT_TO_AUDITEE)
        context = dashboard_context(self.auditee)
        self.assertEqual(context["chart_bars"][-1]["count"], 1)
        titles = [alert["title"] for alert in context["alerts"]]
        self.assertNotIn("ملاحظة كيان آخر", titles)
        self.assertNotIn("ملاحظة مُعتمدة غير مُرسلة", titles)

    def test_auditee_without_entity_sees_no_findings(self):
        from apps.core.dashboard import dashboard_context

        orphan = make_user("orphan1", "auditee")
        context = dashboard_context(orphan)
        self.assertEqual(sum(bar["count"] for bar in context["chart_bars"]), 0)
        self.assertEqual(context["alerts"], [])

    def test_auditor_scope_limited_to_membership(self):
        from apps.core.dashboard import dashboard_context

        _make_finding(self.other_engagement, "ملاحظة غير مشارك فيها", self.auditor)
        context = dashboard_context(self.auditor)
        self.assertEqual(context["chart_bars"][-1]["count"], 1)

    def test_alerts_capped_and_tone_ordered(self):
        from apps.core.dashboard import _limit, dashboard_context

        self._own_finding(
            status=FindingStatus.AWAITING_RESPONSE,
            approved_at=timezone.now() - timedelta(days=60),
            closure_due_date=timezone.localdate() - timedelta(days=5),
            response_deadline=timezone.now() + timedelta(days=2),
        )
        ready = _make_finding(self.engagement, "ملاحظة تم الرد عليها", self.auditor)
        Finding.objects.filter(pk=ready.pk).update(status=FindingStatus.RESPONDED)
        order = {"danger": 0, "warning": 1, "info": 2}
        for index in range(6):
            extra = _make_finding(self.engagement, f"ملاحظة متأخرة {index}", self.auditor)
            Finding.objects.filter(pk=extra.pk).update(
                status=FindingStatus.AWAITING_RESPONSE,
                approved_at=timezone.now() - timedelta(days=60 + index),
                closure_due_date=timezone.localdate() - timedelta(days=5 + index),
            )
        context = dashboard_context(self.head)
        self.assertEqual(len(context["alerts"]), 5)
        tones = [order[alert["tone"]] for alert in context["alerts"]]
        self.assertEqual(tones, sorted(tones))
        limited = _limit(
            [{"tone": "info", "date": timezone.localdate(), "kind": "response_ready", "title": "", "url": ""}] * 7
        )
        self.assertEqual(len(limited), 5)

    def test_sysadmin_daily_chart_counts_today(self):
        from apps.core.dashboard import dashboard_context

        sysadmin = make_user("sysroot", "sysadmin")
        # الزرع نفسه يُسجَّل حدثاً (ن-03)، فيُقاس الأساس قبل إضافة أحداث الاختبار.
        baseline = dashboard_context(sysadmin)["chart_bars"][-1]["count"]
        for index in range(3):
            AuditEvent.objects.create(
                id=uuid.uuid4(),
                event_code="login_failed",
                username_snapshot="intruder",
                ip_address="10.0.0.9",
                result=AuditEvent.RESULT_FAILED,
            )
        context = dashboard_context(sysadmin)
        self.assertEqual(len(context["chart_bars"]), 7)
        self.assertEqual(context["chart_bars"][-1]["count"], baseline + 3)
        self.assertTrue(all(alert["kind"] == "audit_event_failed" for alert in context["alerts"]))
        self.assertTrue(all(alert["tone"] == "danger" for alert in context["alerts"]))

    def test_sysadmin_period_scopes_chart(self):
        from apps.core.dashboard import dashboard_context

        sysadmin = make_user("sysroot2", "sysadmin")
        self.assertEqual(len(dashboard_context(sysadmin, "month")["chart_bars"]), 14)
        self.assertEqual(len(dashboard_context(sysadmin, "year")["chart_bars"]), 12)

    def test_widgets_render_on_dashboard_page(self):
        self._own_finding(
            status=FindingStatus.AWAITING_RESPONSE,
            approved_at=timezone.now() - timedelta(days=60),
            closure_due_date=timezone.localdate() - timedelta(days=5),
        )
        _login(self.client, "chief")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "uas-grid2")
        self.assertContains(response, "uas-chart__col")
        self.assertContains(response, "حركة الملاحظات المفتوحة حسب الشهر")
        self.assertContains(response, "تنبيهات وعناية")
        self.assertContains(response, "ملاحظة متأخرة الإغلاق")
