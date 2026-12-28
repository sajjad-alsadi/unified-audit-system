"""تبويبا «الأدلة» و«التقرير» في تفاصيل المهمة (tasks/plan-engagement-tabs-evidence-report.md، PRD س5.2 بند 3).

التبويبان **تجميع لما يراه المستخدم فعلاً** لا كشف جديد: أدلة الأوراق بنطاق `visible_workpapers`، ومرفقات الردود بنطاق
`visible_findings`، والتقارير بصلاحية `reports.view_all` كـ`report_list`. `?tab=` و`?src=` غير موثوقين فيُقبلان من قوائم بيضاء.
"""
import re
from datetime import date

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.engagements.models import Engagement, EngagementMember, WorkProgram, WorkProgramProcedure, next_sequence
from apps.findings.models import Finding, Impact, Likelihood, RiskCategory, RootCauseCategory, Source
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.reports.models import PeriodicReport, ReportPreparer
from apps.responses.models import ManagementResponse, ResponseAttachment
from apps.universe.models import AuditableEntity
from apps.workpapers.models import EvidenceFile, Workpaper

from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now

WP_FILE = "دليل-ورقة-العمل-ظاهر.pdf"
WP_FILE_DELETED = "دليل-ورقة-محذوف.pdf"
WP_FILE_OTHER = "دليل-مهمة-أخرى.pdf"
RESP_FILE = "مرفق-الرد-ظاهر.pdf"
RESP_FILE_DELETED = "مرفق-رد-محذوف.pdf"
RESP_FILE_DELETED_RESPONSE = "مرفق-رد-ملغى.pdf"
RESP_FILE_OTHER = "مرفق-مهمة-أخرى.pdf"
XSS_FILE = "<script>alert(1)</script>.pdf"


def _evidence(workpaper, name, user, deleted=False):
    return EvidenceFile.objects.create(
        workpaper=workpaper, file=f"evidence/{name}", original_filename=name, content_type="application/pdf",
        size_bytes=1234, sha256="a" * 64, pan_attestation=True, uploaded_by=user, is_deleted=deleted,
    )


def _attachment(response, name, user, deleted=False):
    return ResponseAttachment.objects.create(
        response=response, file=f"attachments/{name}", original_name=name, content_type="application/pdf",
        size_bytes=2345, sha256="b" * 64, uploaded_by=user, is_deleted=deleted,
    )


class EvidenceReportTabsTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief2", "head")
        self.supervisor = make_user("planner2", "supervisor", division="financial_audit")
        self.other_supervisor = make_user("planner_other", "supervisor", division="control")
        self.auditor = make_user("auditor_member", "auditor")
        self.outsider = make_user("auditor_outsider", "auditor")
        self.viewer = make_user("watcher2", "viewer")
        self.sysadmin = make_user("sysadmin2", "sysadmin")
        self.entity = AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department")
        self.auditee = make_user("client_a", "auditee", entity=self.entity)
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة", created_by=self.head)
        item = PlanItem.objects.create(
            annual_plan=plan, sequence=1, activity_name="تدقيق", quarter="q2", linked_entity=self.entity, audit_type="technical",
            audit_method="desk", mandatory_reference=MandatoryReference.objects.get(code="iso_27001"), planned_hours=10,
            created_by=self.head, updated_by=self.head,
        )
        self.engagement = self._engagement(item, "financial_audit")
        self.other_engagement = self._engagement(item, "control")
        for user in (self.auditor, self.supervisor):
            EngagementMember.objects.create(engagement=self.engagement, user=user)
        self.workpaper = self._workpaper(self.engagement, "ورقة المهمة")
        self.other_workpaper = self._workpaper(self.other_engagement, "ورقة مهمة أخرى")
        _evidence(self.workpaper, WP_FILE, self.auditor)
        _evidence(self.workpaper, WP_FILE_DELETED, self.auditor, deleted=True)
        _evidence(self.other_workpaper, WP_FILE_OTHER, self.auditor)
        self.finding = self._finding(self.engagement)
        self.other_finding = self._finding(self.other_engagement)
        self.response = self._response(self.finding)
        _attachment(self.response, RESP_FILE, self.auditee)
        _attachment(self.response, RESP_FILE_DELETED, self.auditee, deleted=True)
        cancelled = self._response(self.finding, version=2)
        _attachment(cancelled, RESP_FILE_DELETED_RESPONSE, self.auditee)
        ManagementResponse.objects.filter(pk=cancelled.pk).update(is_deleted=True)
        _attachment(self._response(self.other_finding), RESP_FILE_OTHER, self.auditee)
        self.report = self._report(self.engagement, 1)
        self.other_report = self._report(self.other_engagement, 2)
        self.floating_report = self._report(None, 3, report_type="department_monthly")

    # ---- بناء البيانات
    def _engagement(self, item, division):
        return Engagement.objects.create(
            engagement_year=2026, sequence=next_sequence(2026), quarter="q2", plan_item=item, division=division,
            title_ar=f"مهمة {division}", linked_entity=self.entity, engagement_type="technical", audit_method="desk",
            planned_hours=10, lead_supervisor=self.supervisor, created_by=self.head, updated_by=self.head,
        )

    def _workpaper(self, engagement, title):
        program = WorkProgram.objects.create(engagement=engagement, created_by=self.supervisor)
        procedure = WorkProgramProcedure.objects.create(work_program=program, sequence=1, description="إجراء")
        return Workpaper.objects.create(
            procedure=procedure, title_ar=title, title_en=title, prepared_by=self.auditor, created_by=self.auditor
        )

    def _finding(self, engagement):
        return Finding.objects.create(
            engagement=engagement, title_ar="ملاحظة", finding_type="design_deficiency", likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH, source=Source.INTERNAL_AUDIT, risk_category=RiskCategory.INFOSEC, cause="س.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"), effect="أ.", statement="ن.",
            recommendation_summary="ت.", prepared_by=self.auditor,
        )

    def _response(self, finding, version=1):
        Finding.objects.filter(pk=finding.pk).update(status="awaiting_response")
        finding.refresh_from_db()
        from datetime import timedelta
        from django.utils import timezone
        return ManagementResponse.objects.create(
            finding=finding, version=version, stance="agree", processing_plan="خطة", target_date=date(2026, 12, 31),
            response_deadline=timezone.now() + timedelta(days=3), submitted_by=self.auditee,
        )

    def _report(self, engagement, number, report_type="engagement_results"):
        return PeriodicReport.objects.create(
            report_type=report_type, engagement=engagement, period_year=2026, report_number=number, created_by=self.head
        )

    # ---- مساعدات الطلب
    def _login(self, username):
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        user = User.objects.get(username=username)
        if not user.mfa_enabled:
            enable_mfa(user)
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})

    def _get(self, username, tab, extra=None, engagement=None):
        self._login(username)
        url = reverse("engagements:engagement_detail", args=[(engagement or self.engagement).pk])
        return self.client.get(url, {"tab": tab, **(extra or {})})

    @staticmethod
    def _tab_keys(response):
        nav = re.search(r'<nav class="uas-tabnav".*?</nav>', response.content.decode(), re.S).group(0)
        return re.findall(r'href="[^"]*[?&]tab=([a-z_]+)"', nav)

    # ---- ظهور التبويبين وحدود الأدوار
    def test_both_tabs_are_visible_to_the_four_roles_that_open_the_page(self):
        for username in ("chief2", "planner2", "auditor_member", "watcher2"):
            with self.subTest(user=username):
                keys = self._tab_keys(self._get(username, "overview"))
                self.assertIn("evidence", keys)
                self.assertIn("report", keys)
                if "workpapers" in keys:  # المطّلع لا يرى تبويب أوراق العمل أصلاً
                    self.assertLess(keys.index("workpapers"), keys.index("evidence"))
                self.assertLess(keys.index("evidence"), keys.index("findings"))
                self.assertLess(keys.index("findings"), keys.index("report"))

    def test_sysadmin_and_auditee_still_get_403_on_both_tabs(self):
        for username in ("sysadmin2", "client_a"):
            for tab in ("evidence", "report"):
                with self.subTest(user=username, tab=tab):
                    self.assertEqual(self._get(username, tab).status_code, 403)

    # ---- أدلة أوراق العمل
    def test_workpaper_evidence_lists_only_this_engagements_live_files(self):
        response = self._get("chief2", "evidence")
        self.assertContains(response, WP_FILE)
        for hidden in (WP_FILE_DELETED, WP_FILE_OTHER, RESP_FILE):
            self.assertNotContains(response, hidden)
        self.assertContains(response, reverse("workpapers:evidence_download", args=[self.workpaper.pk, EvidenceFile.objects.get(original_filename=WP_FILE).pk]))

    def test_soft_deleted_workpaper_hides_its_evidence(self):
        Workpaper.objects.filter(pk=self.workpaper.pk).update(is_deleted=True)
        self.assertNotContains(self._get("chief2", "evidence"), WP_FILE)

    def test_evidence_is_scoped_by_workpaper_visibility(self):
        """مشرف شعبة أخرى غير عضو ومدقق غير عضو لا يريان أدلة أوراق المهمة (النطاق نفسه لتبويب أوراق العمل)."""
        for username in ("planner_other", "auditor_outsider"):
            with self.subTest(user=username):
                self.assertNotContains(self._get(username, "evidence", {"src": "workpapers"}), WP_FILE)

    # ---- مرفقات ردود الإدارة
    def test_response_attachments_list_only_live_rows_of_this_engagement(self):
        response = self._get("chief2", "evidence", {"src": "responses"})
        self.assertContains(response, RESP_FILE)
        for hidden in (RESP_FILE_DELETED, RESP_FILE_DELETED_RESPONSE, RESP_FILE_OTHER, WP_FILE):
            self.assertNotContains(response, hidden)
        attachment = ResponseAttachment.objects.get(original_name=RESP_FILE)
        self.assertContains(response, reverse("responses:attachment_download", args=[attachment.pk]))

    def test_response_attachments_follow_visible_findings_scope(self):
        """مشرف شعبة أخرى غير عضو لا يراها؛ المدقق والمطّلع يريانها كما في `visible_findings` و`response_detail` القائمين."""
        self.assertNotContains(self._get("planner_other", "evidence", {"src": "responses"}), RESP_FILE)
        for username in ("auditor_outsider", "watcher2", "auditor_member", "planner2"):
            with self.subTest(user=username):
                self.assertContains(self._get(username, "evidence", {"src": "responses"}), RESP_FILE)

    def test_viewer_sees_response_attachments_only(self):
        response = self._get("watcher2", "evidence")
        self.assertContains(response, RESP_FILE)
        self.assertNotContains(response, WP_FILE)
        self.assertNotContains(response, "src=workpapers")

    def test_src_param_is_allowlisted(self):
        for bad in ("", "nope", "../../etc/passwd", "<script>", "WORKPAPERS", "x" * 300):
            with self.subTest(src=bad):
                response = self._get("chief2", "evidence", {"src": bad})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, WP_FILE)  # المصدر الافتراضي لمن يرى الأوراق

    def test_file_names_are_escaped(self):
        _evidence(self.workpaper, XSS_FILE, self.auditor)
        html = self._get("chief2", "evidence").content.decode()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)

    def test_download_links_are_never_boosted(self):
        for src, route in (("workpapers", "evidence_download"), ("responses", "attachment_download")):
            with self.subTest(src=src):
                html = self._get("chief2", "evidence", {"src": src}).content.decode()
                prefix = reverse("workpapers:evidence_download", args=[self.workpaper.pk, EvidenceFile.objects.get(original_filename=WP_FILE).pk]) if src == "workpapers" else reverse("responses:attachment_download", args=[ResponseAttachment.objects.get(original_name=RESP_FILE).pk])
                links = [a for a in re.findall(r"<a\b[^>]*>", html) if prefix in a]
                self.assertTrue(links, f"لا رابط تنزيل للمصدر {src}")
                for link in links:
                    self.assertIn('hx-boost="false"', link)

    def test_query_count_does_not_grow_with_the_number_of_files(self):
        self._login("chief2")
        url = reverse("engagements:engagement_detail", args=[self.engagement.pk])
        with CaptureQueriesContext(connection) as small:
            self.client.get(url, {"tab": "evidence"})
        for i in range(20):
            _evidence(self.workpaper, f"إضافي-{i}.pdf", self.auditor)
        with CaptureQueriesContext(connection) as large:
            self.client.get(url, {"tab": "evidence"})
        self.assertEqual(len(large), len(small), "عدد الاستعلامات يتبع عدد الصفوف (N+1)")

    def test_evidence_is_paginated(self):
        for i in range(30):
            _evidence(self.workpaper, f"ملف-{i:02d}.pdf", self.auditor)
        first = self._get("chief2", "evidence")
        self.assertContains(first, "uas-pager")
        second = self._get("chief2", "evidence", {"page": "2"})
        self.assertEqual(second.status_code, 200)

    # ---- التقرير
    def test_report_tab_lists_only_this_engagements_reports_in_every_state(self):
        PeriodicReport.objects.filter(pk=self.report.pk).update(state="draft")
        for username in ("chief2", "planner2", "auditor_member", "watcher2"):
            with self.subTest(user=username):
                response = self._get(username, "report")
                self.assertContains(response, reverse("reports:report_detail", args=[self.report.pk]))
                for hidden in (self.other_report, self.floating_report):
                    self.assertNotContains(response, reverse("reports:report_detail", args=[hidden.pk]))

    def _report_with(self, number, state, *preparers):
        report = self._report(self.engagement, number)
        PeriodicReport.objects.filter(pk=report.pk).update(state=state)
        for position, user in enumerate(preparers, start=1):
            ReportPreparer.objects.create(report=report, user=user, position=position)
        return report

    def test_report_tab_names_every_preparer_as_the_report_page_does(self):
        """المسودة بفريقها الآن، وغيرها بمن ثبت عند إرساله، وما سبق حفظهم بمنشئه."""
        EngagementMember.objects.filter(engagement=self.engagement, user=self.supervisor).update(role_in_team="lead_supervisor")
        left = ReportPreparer.objects.create(report=self._report_with(4, "under_review", self.outsider, self.auditor), user=self.viewer)
        self._report_with(5, "issued")
        expected = {1: [self.head, self.auditor], 4: [self.outsider, self.auditor], 5: [self.head]}
        for prefix, comma in (("", "،"), ("/en", ",")):
            self._login("chief2")
            html = self.client.get(prefix + reverse("engagements:engagement_detail", args=[self.engagement.pk]), {"tab": "report"}).content.decode()
            rows = {number: row for row in html.split("<tr>") for number in expected if f"2026/{number}<" in row}
            for number, users in expected.items():
                with self.subTest(prefix=prefix, number=number):
                    self.assertIn(f">{f'{comma} '.join(f'<bdi>{user}</bdi>' for user in users)}</span></td>", rows[number])
                    report = PeriodicReport.objects.get(engagement=self.engagement, report_number=number)
                    self.assertEqual(report.printed_preparers(), users)
            self.assertNotIn(str(left.user), rows[4])

    def test_report_tab_queries_do_not_grow_with_reports_or_preparers(self):
        self._login("chief2")
        url = reverse("engagements:engagement_detail", args=[self.engagement.pk])
        self._report_with(4, "under_review", self.auditor)
        with CaptureQueriesContext(connection) as few:
            self.client.get(url, {"tab": "report"})
        for number in range(5, 15):
            creator = make_user(f"creator{number}", "auditor")
            self._report_with(number, "under_review" if number % 2 else "draft", creator, self.auditor, self.supervisor)
            PeriodicReport.objects.filter(engagement=self.engagement, report_number=number).update(created_by=creator)
            EngagementMember.objects.create(engagement=self.engagement, user=creator)
        with CaptureQueriesContext(connection) as many:
            self.client.get(url, {"tab": "report"})
        self.assertEqual(len(many), len(few), "عدد الاستعلامات يتبع عدد الصفوف (N+1)")

    def test_other_tabs_do_not_leak_the_new_tabs_content(self):
        for tab in ("overview", "workpapers", "findings"):
            with self.subTest(tab=tab):
                response = self._get("chief2", tab)
                for text in (WP_FILE, RESP_FILE, reverse("reports:report_detail", args=[self.report.pk])):
                    self.assertNotContains(response, text)

    def test_inactive_new_tabs_data_is_not_computed(self):
        self._login("chief2")
        response = self.client.get(reverse("engagements:engagement_detail", args=[self.engagement.pk]))
        for key in ("evidence_page", "evidence_sources", "report_page"):
            self.assertNotIn(key, response.context, f"{key} حُسب والتبويب غير نشط")
