"""ما تعرضه صفحة التقرير من إجراءات هو ما يقبله الخادم من المستخدم نفسه الآن، وترتيب المراجع المركّبة في ملفه."""
import io
import re
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import transaction
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import translation
from pypdf import PdfReader

from apps.auditlog.models import AuditEvent
from apps.correspondence.models import Direction, RegisterCounter
from apps.planning.models import AnnualPlan, PlanStatus
from apps.reports import pdf as pdf_service
from apps.reports.models import AnnualAuditOpinion, PeriodicReport, ReportState, ReportType
from tests.base import enable_mfa, make_user
from tests.test_correspondence_archive import DECEMBER
from tests.test_correspondence_reports import NOT_OPEN, UNSET_TITLE, ReportTestCase, text_of

# الإجراء ← (اسم الرابط، بيانات الطلب، حدث نجاحه)
FORMS = {
    "submit": ("report_submit_review", {}, "report_submitted_review"),
    "review": ("report_review", {}, "report_reviewed"),
    "return": ("report_return_draft", {}, "report_returned_draft"),
    "approve": ("report_approve", {}, "report_approved"),
    "issue": ("report_issue", {}, "report_issued"),
    "correct": ("report_correct", {"reason": "تصويب"}, "report_correction_submitted"),
    "distribute": (
        "report_distribute",
        {"recipient_entity": "compliance", "channel": "تسليم مباشر", "distributed_on": "2026/12/20"},
        "report_distributed",
    ),
    "approve opinion": ("annual_opinion_approve", {}, "annual_opinion_approved"),
    "write opinion": ("annual_opinion_write", {"body": "نص معدّل"}, "annual_opinion_saved"),
}
OPINION_REQUIRED = "دون رأي مهني مكتمل ومعتمد"


def url_in(lang, name, *args):
    """الطلب السابق يعيد اللغة إلى الافتراضية، فتُضبط لكل رابط وحده."""
    with translation.override(lang):
        return reverse(name, args=args)


class ReportActionsTests(ReportTestCase):
    def setUp(self):
        super().setUp()
        self.untitled = make_user("untitled", "head", head_title="")
        self.sysadmin = make_user("sysadmin_user", "sysadmin")
        for user in (self.untitled, self.sysadmin):
            enable_mfa(user)
        self.readers = (
            self.director, self.deputy, self.untitled, self.division_head, self.other_head, self.member_auditor, self.viewer,
        )

    def annual(self, state=ReportState.UNDER_REVIEW, opinion=None, **fields):
        report = self.make_report(state, report_type=ReportType.ANNUAL_INTERNAL_AUDIT, engagement=None, **fields)
        if opinion is not None:
            row = AnnualAuditOpinion.objects.create(
                report=report, body="رأي", prepared_by=self.member_auditor, last_edited_by=self.member_auditor
            )
            # كما قد يوجد في القاعدة: النموذج لا يقبل اعتماد رأي تقرير معتمد
            AnnualAuditOpinion.objects.filter(pk=row.pk).update(**{"last_edited_by": self.member_auditor, **opinion})
        return report

    def states(self):
        """تقرير في كل حالة، ومعها ما يغيّر المسموح: من أعدّ ومن راجع، والقالب، والرأي السنوي."""
        unreviewed = self.make_report()
        PeriodicReport.objects.filter(pk=unreviewed.pk).update(reviewed_by=None)
        own = self.make_report(created_by=self.director)
        PeriodicReport.objects.filter(pk=own.pk).update(reviewed_by=None)
        by_deputy = self.make_report()
        PeriodicReport.objects.filter(pk=by_deputy.pk).update(reviewed_by=self.deputy)
        submitted = self.make_report()
        PeriodicReport.objects.filter(pk=submitted.pk).update(reviewed_by=None, submitted_by=self.director)
        approved_opinion = {"approved_by": self.director, "approved_at": DECEMBER}
        distributed = self.issued_report()
        self.go("report_distribute", distributed, **FORMS["distribute"][1])
        pending = self.issued_report()
        self.go("report_correct", pending, reason="تصويب")
        return {
            "مسودة": self.make_report(ReportState.DRAFT),
            "بانتظار المراجعة": unreviewed,
            "أعدّه المدير وينتظر المراجعة": own,
            "أرسله المدير وينتظر المراجعة": submitted,
            "رُوجع": self.make_report(),
            "أعدّه المدير ورُوجع": self.make_report(created_by=self.director),
            "راجعه المعاون": by_deputy,
            "معتمد": self.approved_report(),
            "معتمد بلا قالب": self.make_report(ReportState.APPROVED, report_type=ReportType.QUARTERLY, engagement=None),
            "اعتمده من لا صفة له": self.make_report(ReportState.APPROVED, approved_by=self.untitled),
            "صادر": self.issued_report(),
            "موزّع": distributed,
            "له تصحيح معلّق": pending,
            "مصحّح": self.corrected(self.issued_report()),
            "صدر سابقاً بلا نسخة": self.make_report(ReportState.ISSUED),
            "صدر سابقاً بلا قالب": self.make_report(ReportState.ISSUED, report_type=ReportType.QUARTERLY, engagement=None),
            "سنوي مسودة": self.annual(ReportState.DRAFT),
            "سنوي بلا رأي": self.annual(),
            "سنوي ورأيه مسودة": self.annual(opinion={}),
            "سنوي حرّر المدير رأيه": self.annual(opinion={"last_edited_by": self.director}),
            "سنوي ورأيه معتمد": self.annual(opinion=approved_opinion),
            "سنوي معتمد": self.annual(ReportState.APPROVED, opinion=approved_opinion),
            "سنوي صدر سابقاً ورأيه مسودة": self.annual(ReportState.ISSUED, opinion={}),
        }

    def accepted(self, user, event, call):
        """هل نفّذ الخادم الطلب؟ ثم يُرجَع كل أثر له."""
        with transaction.atomic():
            before = AuditEvent.objects.filter(event_code=event).count()
            response = call(self.as_user(user))
            done = AuditEvent.objects.filter(event_code=event).count() > before
            self.assertIn(response.status_code, (200, 302, 403, 404))
            transaction.set_rollback(True)
        return done

    def test_page_offers_exactly_what_the_server_accepts(self):
        offered = set()
        for state, report in self.states().items():
            for user in self.readers:
                client = self.as_user(user)
                html = {lang: client.get(url_in(lang, "reports:report_detail", report.pk)).content.decode() for lang in ("ar", "en")}
                for name, (view, data, event) in FORMS.items():
                    with self.subTest(state=state, user=user.username, action=name):
                        accepted = self.accepted(user, event, lambda c: c.post(reverse(f"reports:{view}", args=[report.pk]), data))
                        for lang, page in html.items():
                            self.assertEqual(f'"{url_in(lang, f"reports:{view}", report.pk)}"' in page, accepted, lang)
                        if accepted:
                            offered.add((user.username, name))
                with self.subTest(state=state, user=user.username, action="pdf"):
                    url = reverse("reports:report_pdf", args=[report.pk])
                    accepted = self.accepted(user, "report_pdf_viewed", lambda c: c.get(url))
                    self.assertEqual(f'"{url}"' in html["ar"], accepted)
        by_user = {user.username: {name for who, name in offered if who == user.username} for user in self.readers}
        self.assertEqual(by_user["director"], set(FORMS))
        self.assertEqual(by_user["deputy"], set(FORMS))
        self.assertEqual(by_user["division_head"], {"review", "return"})
        self.assertEqual(by_user["member_auditor"], {"submit", "write opinion"})
        self.assertEqual(by_user["viewer"], set())
        self.assertNotIn("approve", by_user["untitled"])

    def test_english_requests_are_judged_the_same(self):
        report = self.approved_report()
        url = url_in("en", "reports:report_issue", report.pk)
        self.assertTrue(url.startswith("/en/"))
        for user, accepted in ((self.director, True), (self.division_head, False), (self.member_auditor, False), (self.viewer, False)):
            with self.subTest(user.username):
                self.assertEqual(self.accepted(user, "report_issued", lambda c: c.post(url)), accepted)

    def test_page_itself_stays_closed_to_those_without_it(self):
        report = self.approved_report()
        for user in (self.auditee, self.sysadmin):
            for lang in ("ar", "en"):
                response = self.as_user(user).get(url_in(lang, "reports:report_detail", report.pk))
                self.assertEqual(response.status_code, 403)

    def test_protected_copy_links_follow_the_distribution_permission(self):
        report = self.states()["موزّع"]
        distribution = report.versions.get().distributions.get()
        for view, event in (
            ("distribution_password", "distribution_password_viewed"), ("distribution_download", "distribution_downloaded"),
        ):
            url = reverse(f"reports:{view}", args=[distribution.pk])
            for user in self.readers:
                with self.subTest(view=view, user=user.username):
                    shown = url in self.page(report, user).content.decode()
                    self.assertEqual(shown, self.accepted(user, event, lambda c: c.get(url)))
                    self.assertEqual(shown, user in (self.director, self.deputy, self.untitled))
        self.assertNotContains(self.page(report, self.viewer), 'data-label="إجراءات"')

    def test_list_offers_only_the_pages_the_user_may_open(self):
        names = ("report_create", "kpi_dashboard", "role_exchange", "text_list", "import_dashboard")
        for lang in ("ar", "en"):
            for user in self.readers:
                client = self.as_user(user)
                html = client.get(url_in(lang, "reports:list")).content.decode()
                for name in names:
                    with self.subTest(lang=lang, user=user.username, link=name):
                        url = url_in(lang, f"reports:{name}")
                        self.assertEqual(f'href="{url}"' in html, client.get(url).status_code == 200)

    def test_engagement_reference_is_isolated_on_screen(self):
        report = self.make_report(ReportState.ISSUED)
        client = self.as_user(self.director)
        for lang in ("ar", "en"):
            for name, args in (("list", ()), ("report_detail", (report.pk,))):
                with self.subTest(lang=lang, page=name):
                    html = client.get(url_in(lang, f"reports:{name}", *args)).content.decode()
                    self.assertIn(f"<td{{}}><bdi>{report.engagement_ref}</bdi></td>".format(
                        f' class="col-text" data-label="{"المهمة" if lang == "ar" else "Engagement"}"' if name == "list" else ""
                    ), html)

    def test_next_year_plan_is_a_link_only_for_those_who_open_plans(self):
        plan = AnnualPlan.objects.create(year=2027, title_ar="خطة السنة التالية", created_by=self.director)
        AnnualPlan.objects.filter(pk=plan.pk).update(status=PlanStatus.EFFECTIVE)
        report, url = self.annual(), reverse("planning:plan_detail", args=[plan.pk])
        for user in self.readers:
            with self.subTest(user.username):
                page = self.page(report, user)
                self.assertContains(page, "خطة السنة التالية")
                self.assertEqual(url in page.content.decode(), self.as_user(user).get(url).status_code == 200)

    def test_warnings_reach_only_the_one_whose_action_they_stop(self):
        reviewed, own = self.make_report(), self.make_report(created_by=self.untitled)
        approved, annual = self.approved_report(), self.annual()
        self.set_title(self.deputy, "")
        RegisterCounter.objects.filter(direction=Direction.OUTGOING).update(opening_number=None)
        for report, text, seen_by in (
            (reviewed, UNSET_TITLE, {self.deputy, self.untitled}),
            (own, UNSET_TITLE, {self.deputy}),  # من أعدّه لا يعتمده، فلا تعنيه صفته هنا
            (approved, NOT_OPEN, {self.director, self.deputy, self.untitled}),
            (annual, OPINION_REQUIRED, {self.director}),  # ومن لا صفة له تُعرض له صفته أولاً
        ):
            for user in self.readers:
                with self.subTest(text=text, user=user.username):
                    self.assertEqual(text in text_of(self.page(report, user).content.decode()), user in seen_by)

    def test_server_still_explains_the_refusal_of_a_stale_page(self):
        own = self.make_report(created_by=self.director)
        self.assertContains(self.go("report_approve", own), "معتمد التقرير يجب أن يختلف عن مُعِدّه وعن مراجعه")
        PeriodicReport.objects.filter(pk=own.pk).update(reviewed_by=None)
        self.assertContains(self.go("report_review", own), "مراجع التقرير يجب أن يختلف عن مُعِدّه")
        self.assertContains(self.go("report_approve", own, self.deputy), "لا يُعتمد التقرير قبل إتمام مراجعة الشعبة")

    def test_the_model_refuses_even_if_the_shared_check_is_bypassed(self):
        own = self.make_report(created_by=self.director)
        with mock.patch("apps.reports.actions.refusal", return_value=None):
            self.go("report_approve", own)
        self.assertEqual(self.now(own).state, ReportState.UNDER_REVIEW)
        own.state, own.approved_by = ReportState.APPROVED, self.director
        with self.assertRaises(ValidationError):
            own.save()

    def test_permission_is_checked_before_the_state(self):
        for name, (view, data, _event) in FORMS.items():
            with self.subTest(name):
                response = self.as_user(self.viewer).post(reverse(f"reports:{view}", args=[self.make_report().pk]), data)
                self.assertEqual(response.status_code, 403)


REFERENCE = "1-1-2026-Q1-2026"
SNAPSHOT = {
    "report": {"report_type": "annual_internal_audit", "period_year": 2026, "period_quarter": "", "get_period_quarter_display": ""},
    "engagement": None,
    "engagement_ref": REFERENCE,
    "findings": [],
    "texts": {},
    "annual_kpis": {"regulatory": [], "performance": []},
    "annual_opinion": None,
    "next_year_plan": {"title_ar": "خطة", "year": 2027, "get_status_display": "فعّالة", "external_decision_ref": "2026-7-12"},
}


class PdfDirectionTests(SimpleTestCase):
    """المرجع اللاتيني المركّب يُطبع بترتيبه داخل السطر العربي؛ يُقرأ من الملف الناتج لا من القالب."""

    def pdf_text(self, html):
        reader = PdfReader(io.BytesIO(pdf_service.html_to_pdf(html)))
        return re.sub(r"\s+", "", "".join(page.extract_text() for page in reader.pages)), reader.metadata.title

    def render(self, **snapshot):
        report = PeriodicReport(report_type=ReportType.ANNUAL_INTERNAL_AUDIT, period_year=2026, report_number=5)
        context = pdf_service._context_from_snapshot(report, {**SNAPSHOT, **snapshot}, watermarked=False, version_no=None)
        return self.pdf_text(render_to_string("reports/engagement_results_pdf.html", context))

    def test_engagement_reference_keeps_its_order(self):
        for lang in ("ar", "en"):
            with self.subTest(lang), translation.override(lang):
                text, title = self.render()
                self.assertIn(REFERENCE, text)
                self.assertIn(f"\u2066{REFERENCE}\u2069", title)

    def test_decision_reference_keeps_its_order(self):
        for reference in ("2026-7-12", "2026-BOD-7"):
            with self.subTest(reference):
                plan = {**SNAPSHOT["next_year_plan"], "external_decision_ref": reference}
                self.assertIn(reference, self.render(next_year_plan=plan)[0])

    def test_management_pack_references_keep_their_order(self):
        for reference in ("2026-7-12", "2026-BOD-7"):
            plan = {"title_ar": "خطة", "get_status_display": "فعّالة", "external_decision_ref": reference}
            html = render_to_string(
                "reports/management_pack_pdf.html",
                {"year": 2026, "current_plan": plan, "next_plan": plan, "font_dir": "file:///"},
            )
            with self.subTest(reference):
                self.assertEqual(self.pdf_text(html)[0].count(reference), 2)

    def test_isolation_is_in_the_template_not_in_the_snapshot(self):
        before = pdf_service.snapshot_sha256(SNAPSHOT)
        self.render()
        self.assertEqual(pdf_service.snapshot_sha256(SNAPSHOT), before)
        self.assertNotIn("\u2066", str(SNAPSHOT))
