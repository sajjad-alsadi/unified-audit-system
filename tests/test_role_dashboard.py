from datetime import timedelta
import uuid

from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import next_sequence
from apps.findings.models import Finding
from apps.findings.models import FollowupRound
from apps.findings.models import FollowupRoundStatus
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.core.dashboard import dashboard_context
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


class SupervisorScopeTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.entity = AuditableEntity.objects.create(name_ar="شعبة التسويات", entity_type="department")
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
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

    def test_supervisor_counts_stay_within_scope(self):
        in_scope = make_user("sup_in", "supervisor", division="financial_audit")
        out_scope = make_user("sup_out", "supervisor", division="other_division")
        self.assertEqual(dashboard_context(in_scope)["papers_pending"], 1)
        self.assertEqual(dashboard_context(out_scope)["papers_pending"], 0)


class KpiCardZeroValueTests(TestCase):
    def test_zero_value_is_displayed(self):
        html = render_to_string("components/kpi_card.html", {"label": "بطاقة", "value": 0})
        self.assertIn('<div class="uas-kpi__value">0</div>', html)

    def test_zero_percent_bar_is_displayed(self):
        html = render_to_string("components/kpi_card.html", {"label": "بطاقة", "value": 5, "percent": 0})
        self.assertIn("<progress", html)

    def test_missing_value_is_hidden(self):
        html = render_to_string("components/kpi_card.html", {"label": "بطاقة"})
        self.assertNotIn("uas-kpi__value", html)
