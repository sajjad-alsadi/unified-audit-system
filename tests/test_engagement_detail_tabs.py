"""تبويب تفاصيل المهمة (P4-أ، PRD س5.2 بند 3، tasks/plan-ui-page-migration.md §3-D1).

التبويب خادمي بالمعامل `?tab=`: القيمة غير موثوقة فتُقبل من قائمة بيضاء ومحدودة بما يراه دور المستخدم أصلاً،
ولا يُحمَّل ولا يُعرض إلا محتوى التبويب النشط (فلا يتسرب محتوى تبويب غير مسموح، ولا تُحسب بياناته).
"""
from datetime import date

from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import WorkProgram
from apps.engagements.models import WorkProgramProcedure
from apps.engagements.models import next_sequence
from apps.findings.models import Finding
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import RiskCategory
from apps.findings.models import RootCauseCategory
from apps.findings.models import Source
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.tasks.models import Task
from apps.universe.models import AuditableEntity
from apps.workpapers.models import Workpaper

from tests.base import BaseUserTestCase
from tests.base import TEST_PASSWORD
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now

PAPER = "ورقة عمل مميّزة للتبويب"
FINDING = "ملاحظة مميّزة للتبويب"
TASK = "مهمة فرعية مميّزة للتبويب"
TEAM_HEADING = "فريق المهمة"
PROGRAM_LINK = "فتح برنامج العمل"


class EngagementDetailTabsTests(BaseUserTestCase):
    def test_commission_reference_is_isolated(self):
        """بلا عزل يُعرض 4/1/12-A في الصفحة العربية A-4/1/12."""
        Engagement.objects.filter(pk=self.engagement.pk).update(is_unscheduled=True, plan_item=None, commission_ref="4/1/12-A")
        self._login("chief")
        for prefix, label in (("", "مرجع التكليف"), ("/en", "Directive reference")):
            with self.subTest(prefix=prefix):
                page = self.client.get(prefix + reverse("engagements:engagement_detail", args=[self.engagement.pk]))
                self.assertContains(page, f"{label}: <bdi>4/1/12-A</bdi>")

    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.viewer = make_user("watcher", "viewer")
        entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan, sequence=1, activity_name="تدقيق حوكمة", quarter="q2", linked_entity=entity,
            audit_type="technical", audit_method="desk", mandatory_reference=MandatoryReference.objects.get(code="iso_27001"),
            planned_hours=120, created_by=self.head, updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026, sequence=next_sequence(2026), quarter="q2", plan_item=item, division="financial_audit",
            title_ar="مهمة تدقيق الحوكمة", linked_entity=entity, engagement_type="technical", audit_method="desk",
            planned_hours=120, lead_supervisor=self.supervisor, created_by=self.head, updated_by=self.head,
        )
        for user in (self.auditor, self.supervisor):
            EngagementMember.objects.create(engagement=self.engagement, user=user)
        program = WorkProgram.objects.create(engagement=self.engagement, created_by=self.supervisor)
        procedure = WorkProgramProcedure.objects.create(work_program=program, sequence=1, description="إجراء اختبار")
        Workpaper.objects.create(
            procedure=procedure, title_ar=PAPER, title_en="Tab paper", prepared_by=self.auditor, created_by=self.auditor
        )
        Finding.objects.create(
            engagement=self.engagement, title_ar=FINDING, finding_type="design_deficiency", likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH, source=Source.INTERNAL_AUDIT, risk_category=RiskCategory.INFOSEC, cause="سبب.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"), effect="أثر.", statement="نص.",
            recommendation_summary="توصية.", prepared_by=self.auditor,
        )
        Task.objects.create(
            engagement=self.engagement, title_ar=TASK, assignee=self.auditor, assigned_by=self.supervisor,
            due_date=date(2026, 5, 20), created_by=self.supervisor, updated_by=self.supervisor,
        )

    def _login(self, username):
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        user = User.objects.get(username=username)
        if not user.mfa_enabled:
            enable_mfa(user)
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})

    def _get(self, username, tab=None, path=None):
        self._login(username)
        url = path or reverse("engagements:engagement_detail", args=[self.engagement.pk])
        return self.client.get(url, {"tab": tab} if tab is not None else {})

    def _links(self, response):
        """المفاتيح الظاهرة في شريط التبويب بترتيبها، والنشط منها."""
        import re

        html = response.content.decode()
        nav = re.search(r'<nav class="uas-tabnav".*?</nav>', html, re.S)
        self.assertIsNotNone(nav, "شريط التبويب غائب")
        keys = re.findall(r'href="[^"]*[?&]tab=([a-z_]+)"', nav.group(0))
        active = re.findall(r'href="[^"]*[?&]tab=([a-z_]+)"[^>]*aria-current="page"', nav.group(0))
        return keys, active

    # الافتراضي والعزل بين التبويبات
    def test_default_is_overview_with_team_and_no_other_tab_content(self):
        response = self._get("chief")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, TEAM_HEADING)
        for text in (PAPER, FINDING, TASK, PROGRAM_LINK):
            self.assertNotContains(response, text)
        keys, active = self._links(response)
        self.assertEqual(active, ["overview"])
        self.assertEqual(keys, ["overview", "tasks", "program", "workpapers", "evidence", "findings", "report", "letters"])  # + الأدلة والتقرير (PRD س5.2 بند 3)

    def test_each_tab_shows_only_its_own_content(self):
        marks = {"tasks": TASK, "program": PROGRAM_LINK, "workpapers": PAPER, "findings": FINDING}
        for tab, own in marks.items():
            with self.subTest(tab=tab):
                response = self._get("chief", tab)
                self.assertContains(response, own)
                self.assertNotContains(response, TEAM_HEADING)
                for other_tab, other in marks.items():
                    if other_tab != tab:
                        self.assertNotContains(response, other)
                self.assertEqual(self._links(response)[1], [tab])

    def test_inactive_tabs_data_is_not_computed(self):
        context = self._get("chief").context
        self.assertEqual(context["findings_rows"], [])
        self.assertEqual(context["workpaper_rows"], [])
        self.assertEqual(list(context["tasks"]), [])

    # القيمة غير الموثوقة
    def test_unknown_or_hostile_tab_falls_back_to_overview(self):
        for bad in ("", "nope", "../../etc/passwd", "<script>alert(1)</script>", "findings'--", "FINDINGS", "x" * 500):
            with self.subTest(tab=bad[:20]):
                response = self._get("chief", bad)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, TEAM_HEADING)
                self.assertNotContains(response, "<script>alert(1)</script>")
                self.assertEqual(self._links(response)[1], ["overview"])

    # الصلاحيات: التبويب لا يوسّع ما يراه الدور
    def test_viewer_tabs_are_limited_to_what_the_role_sees(self):
        response = self._get("watcher")
        keys, _ = self._links(response)
        self.assertEqual(keys, ["overview", "program", "evidence", "findings", "report"])  # الأدلة لمرفقات الردود فقط، والتقرير بـreports.view_all

    def test_viewer_cannot_reach_workpapers_or_tasks_by_param(self):
        for tab in ("workpapers", "tasks"):
            with self.subTest(tab=tab):
                response = self._get("watcher", tab)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, PAPER)
                self.assertNotContains(response, TASK)
                self.assertEqual(self._links(response)[1], ["overview"])

    def test_sysadmin_and_auditee_still_get_403(self):
        make_user("sysadmin1", "sysadmin")
        make_user("auditee1", "auditee")
        for username in ("sysadmin1", "auditee1"):
            for tab in (None, "findings", "workpapers"):
                with self.subTest(user=username, tab=tab):
                    self.assertEqual(self._get(username, tab).status_code, 403)

    # المسارات والترجمة
    def test_english_path_renders_the_requested_tab(self):
        path = f"/en/engagements/{self.engagement.pk}/"
        response = self._get("chief", "workpapers", path=path)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'lang="en"')
        self.assertContains(response, PAPER)  # عنوان الورقة يُعرض بالعربية في المسارين (سلوك قائم لا يمسه P4-أ)
        keys, active = self._links(response)
        self.assertEqual(active, ["workpapers"])
        for label in ("Overview", "Sub-tasks", "Work program", "Workpapers", "Findings", "Engagement sections"):
            self.assertContains(response, label)
        self.assertTrue(all(f"/en/engagements/{self.engagement.pk}/" in link for link in self._tab_hrefs(response)))

    def _tab_hrefs(self, response):
        import re

        nav = re.search(r'<nav class="uas-tabnav".*?</nav>', response.content.decode(), re.S).group(0)
        return re.findall(r'href="([^"]+)"', nav)

    # الروابط الراجعة تعيد المستخدم إلى تبويبه
    def test_tab_links_are_plain_get_links_without_javascript(self):
        response = self._get("chief")
        for href in self._tab_hrefs(response):
            self.assertIn(f"/engagements/{self.engagement.pk}/", href)
            self.assertIn("?tab=", href)

    # العودة بعد إجراء مرفوض أو منجز تعيد المستخدم إلى تبويبه لا إلى النظرة العامة
    def _tab_path(self, tab):
        return f"{reverse('engagements:engagement_detail', args=[self.engagement.pk])}?tab={tab}"

    def test_rejected_finding_create_returns_to_findings_tab(self):
        make_user("outsider", "auditor")
        self._login("outsider")
        response = self.client.get(reverse("findings:finding_create", args=[self.engagement.pk]))
        self.assertRedirects(response, self._tab_path("findings"), fetch_redirect_response=False)

    def test_rejected_workpaper_create_returns_to_workpapers_tab(self):
        make_user("outsider", "auditor")
        self._login("outsider")
        procedure = self.engagement.work_program.procedures.first()
        response = self.client.get(reverse("workpapers:workpaper_create", args=[procedure.pk]))
        self.assertRedirects(response, self._tab_path("workpapers"), fetch_redirect_response=False)

    def test_task_action_returns_to_tasks_tab(self):
        self._login("auditor1")
        task = Task.objects.get(title_ar=TASK)
        response = self.client.post(reverse("tasks:task_start", args=[task.pk]))
        self.assertRedirects(response, self._tab_path("tasks"), fetch_redirect_response=False)
