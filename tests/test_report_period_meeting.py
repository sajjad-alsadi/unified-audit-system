"""فترة تقرير نتائج التدقيق واجتماع مناقشة ملاحظاته: متى يلزمان، ومن يعدّلهما، ومن يرى أسماء الحضور (PRD 4.8، docs/specs/reporting.md §2.7)."""
from datetime import date, timedelta
from tempfile import TemporaryDirectory
from unittest import mock, skipUnless

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.engagements.models import EngagementMember
from apps.notifications.models import Notification
from apps.reports import actions
from apps.reports import pdf as pdf_service
from apps.reports import views as report_views
from apps.reports.models import LEGACY_TEMPLATE, PeriodicReport, ReportState, ReportType
from tests import test_correspondence_reports as correspondence_reports
from tests import test_report_preparers as preparers
from tests.base import REPORT_DETAILS, assert_rows_locked_before_first_event, enable_mfa, make_user, open_register
from tests.test_correspondence_permissions import _grant
from tests.test_correspondence_reports import Boom, text_of
from tests.test_report_actions import url_in

PERIOD = ("covers_from", "covers_to")
MEETING = ("discussion_held_on", "discussion_attendees")
NO_PERIOD = {"covers_from": None, "covers_to": None}
NO_MEETING = {"discussion_held_on": None, "discussion_attendees": ""}
NAMES = "أول الأسماء السرية\nثاني الأسماء السرية"
SECRET = "الأسماء السرية"
PERIOD_NEEDED = {
    "ar": "تنقص فترة التقرير (من وإلى)، وهي لازمة قبل إرساله ومراجعته واعتماده. "
          "يستطيع إدخالها عضو في فريق المهمة يُعِدّ التقارير، كالمدقق، ويُسند الأعضاء من صفحة المهمة.",
    "en": "The report period (from and to) is missing. It is needed before the report is submitted, reviewed and approved. "
          "A member of the engagement team who prepares reports, such as an auditor, can enter it. Members are assigned on the engagement page.",
}
MEETING_NEEDED = {
    "ar": "ينقص تاريخ اجتماع مناقشة الملاحظات وحضوره، وهما لازمان قبل اعتماد التقرير وإصداره.",
    "en": "The date and attendees of the findings discussion meeting are missing. They are needed before the report is approved and issued.",
}
FORM = {
    "covers_from": "2026/09/01", "covers_to": "2026/09/30",
    "discussion_held_on": "2026/11/20", "discussion_attendees": NAMES,
}
NEW = {
    "covers_from": date(2026, 9, 1), "covers_to": date(2026, 9, 30),
    "discussion_held_on": date(2026, 11, 20), "discussion_attendees": NAMES,
}
SAME = {
    name: value.strftime("%Y/%m/%d") if isinstance(value, date) else value for name, value in REPORT_DETAILS.items()
}
EDIT = "report_details_edit"
NOT_A_DATE = "أدخل تاريخاً صحيحاً."
STALE = {
    "ar": "تغيّرت بيانات التقرير بعد فتح الصفحة، فلم تُحفظ تعديلاتك.",
    "en": "The report details changed after you opened the page, so your edits were not saved.",
}


def details(report):
    return {name: getattr(report, name) for name in (*PERIOD, *MEETING)}


class DetailsTestCase(preparers.PreparersTestCase):
    def legacy(self, **fields):
        """معتمد قبل الترقية بلقطته: لا فترة له ولا اجتماع."""
        report = self.make_report(ReportState.APPROVED, **{**NO_PERIOD, **NO_MEETING, **fields})
        snapshot = pdf_service.build_report_snapshot(report)
        PeriodicReport.objects.filter(pk=report.pk).update(
            approved_content=snapshot, approved_content_sha256=pdf_service.snapshot_sha256(snapshot)
        )
        return self.now(report)

    def issuer(self, name="issuer"):
        user = make_user(name, "viewer")
        enable_mfa(user)  # قبل معاملات الاختبار الفرعية، فلا يُرجَع معها
        return _grant(user, "report.issue")

    def edit(self, report, actor, data=None, lang="ar"):
        """بنموذج فُتح الآن، إلا إن حملت `data` بصمة غيره."""
        seen = {"seen_fingerprint": self.now(report).details_fingerprint()}
        return self.as_user(actor).post(url_in(lang, f"reports:{EDIT}", report.pk), {**seen, **SAME, **(data or {})})

    def form_page(self, report, actor, lang="ar"):
        return self.as_user(actor).get(url_in(lang, f"reports:{EDIT}", report.pk))

    def assertSaved(self, report, expected, response):
        self.assertRedirects(response, url_in("ar", "reports:report_detail", report.pk), fetch_redirect_response=False)
        self.assertEqual(details(self.now(report)), expected)

    def assertEditRefused(self, report, actor, data, field, text, lang="ar"):
        before, events = details(self.now(report)), AuditEvent.objects.count()
        response = self.edit(report, actor, data, lang)
        self.assertEqual(response.status_code, 200)
        self.assertIn(text, " ".join(response.context["form"].errors.get(field, [])))
        self.assertEqual((details(self.now(report)), AuditEvent.objects.count()), (before, events))
        return response


class RequiredTests(DetailsTestCase):
    def assertBlocked(self, action, report, actor, message, state):
        for lang, text in message.items():
            with self.subTest(action=action, lang=lang):
                self.assertIn(text, text_of(self.view(report, actor, lang)))
                self.assertFalse(self.offers(action, report, actor, lang))
                self.assertContains(self.post(action, report, actor, lang), text)
                self.assertEqual(self.now(report).state, state)

    def test_submit_refused_without_period(self):
        report = self.draft(**NO_PERIOD, **NO_MEETING)
        self.assertBlocked("report_submit_review", report, self.member_auditor, PERIOD_NEEDED, ReportState.DRAFT)
        self.assertNotIn(PERIOD_NEEDED["ar"], text_of(self.view(report, self.viewer)))
        self.edit(report, self.member_auditor, NO_MEETING | {"discussion_held_on": ""})
        self.submit(report)  # الاجتماع لا يُطلب للإرسال

    def test_disabled_creator_and_empty_team(self):
        """لا مُعِدّ يعمل: يقرأ المدير من يدخل الفترة، ثم يدخلها عضو يُسنده."""
        report = self.draft(**NO_PERIOD)
        EngagementMember.objects.filter(engagement=self.engagement, role_in_team=EngagementMember.TeamRole.MEMBER).delete()
        User.objects.filter(pk=self.member_auditor.pk).update(is_active=False)
        self.assertBlocked("report_submit_review", report, self.director, PERIOD_NEEDED, ReportState.DRAFT)
        newcomer = make_user("newcomer", "auditor")
        EngagementMember.objects.create(engagement=self.engagement, user=newcomer)
        self.edit(report, newcomer)
        self.assertEqual(self.now(report).covers_from, REPORT_DETAILS["covers_from"])

    def test_member_who_prepares_no_reports_cannot_enter_the_period(self):
        """الرسالة لا تعد كل عضو: المشرف في الفريق لا يُدخلها في المسودة، والمدقق يُدخلها."""
        report = self.draft(**NO_PERIOD)
        for name, role, entered in (("supervising", "supervisor", None), ("auditing", "auditor", REPORT_DETAILS["covers_from"])):
            member = make_user(name, role)
            EngagementMember.objects.create(engagement=self.engagement, user=member)
            with self.subTest(role):
                self.assertEqual(self.offers(EDIT, report, member), entered is not None)
                self.edit(report, member)
                self.assertEqual(self.now(report).covers_from, entered)

    def test_review_refused_without_period(self):
        """قيد المراجعة عند الترقية ولم يُراجَع: إضافة الفترة تمسح المراجعة، فلا تُطلب قبلها."""
        report = self.make_report(**NO_PERIOD)
        PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=None)
        self.assertBlocked("report_review", report, self.division_head, PERIOD_NEEDED, ReportState.UNDER_REVIEW)
        self.assertIsNone(self.now(report).reviewed_by)
        self.assertNotIn(PERIOD_NEEDED["ar"], text_of(self.view(report, self.member_auditor)))  # ليست مراجعته
        self.edit(report, self.division_head, NO_MEETING | {"discussion_held_on": ""})
        self.post("report_review", report, self.division_head)  # والاجتماع لا يُطلب للمراجعة
        self.assertEqual(self.now(report).reviewed_by, self.division_head)

    def test_approve_refused_without_period_or_meeting(self):
        for missing, message in ((NO_PERIOD, PERIOD_NEEDED), (NO_MEETING, MEETING_NEEDED)):
            report = self.make_report(**missing)
            self.assertBlocked("report_approve", report, self.director, message, ReportState.UNDER_REVIEW)
            with self.subTest("النموذج نفسه يرفض", message=message["ar"]):
                report.state, report.approved_by = ReportState.APPROVED, self.director
                with self.assertRaisesMessage(ValidationError, message["ar"]):
                    report.save()
        self.assertFalse(self.events("report_approved").exists())
        self.approved_report()

    def test_other_types_need_neither(self):
        report = self.draft(report_type=ReportType.QUARTERLY, engagement=None, **NO_PERIOD, **NO_MEETING)
        report = self.submit(report)
        self.post("report_review", report, self.division_head)
        self.post("report_approve", report, self.director)
        self.assertEqual(self.now(report).state, ReportState.APPROVED)
        for state in ReportState.values:
            report = self.make_report(state, report_type=ReportType.QUARTERLY, engagement=None, **NO_PERIOD, **NO_MEETING)
            self.assertEqual(self.form_page(report, self.director).status_code, 403)
            self.assertNotIn("اجتماع مناقشة الملاحظات", self.view(report, self.director))

    def test_report_under_review_at_upgrade(self):
        """مراجعه مثبَّت وبلا فترة ولا اجتماع: لا يُعتمد حتى يكتملا وتُعاد مراجعته."""
        report = self.make_report(**NO_PERIOD, **NO_MEETING)
        self.assertBlocked("report_approve", report, self.director, PERIOD_NEEDED, ReportState.UNDER_REVIEW)
        self.assertSaved(report, NEW, self.edit(report, self.division_head, FORM))
        self.assertIsNone(self.now(report).reviewed_by)
        self.post("report_approve", report, self.director)
        self.assertEqual(self.now(report).state, ReportState.UNDER_REVIEW)
        self.post("report_review", report, self.division_head)
        self.post("report_approve", report, self.director)
        self.assertEqual(self.now(report).state, ReportState.APPROVED)

    def test_approved_before_upgrade_needs_meeting_only(self):
        report = self.legacy()
        self.assertBlocked("report_issue", report, self.director, MEETING_NEEDED, ReportState.APPROVED)
        self.assertNotIssued(report)
        self.assertNotIn(PERIOD_NEEDED["ar"], text_of(self.view(report, self.director)))
        page = self.form_page(report, self.director)
        self.assertNotContains(page, 'name="covers_from"')
        self.assertEditRefused(report, self.director, {"discussion_held_on": "", "discussion_attendees": ""}, "discussion_held_on", "مطلوب")
        self.assertSaved(report, {**NO_PERIOD, **{name: NEW[name] for name in MEETING}}, self.edit(report, self.director, FORM))
        after = self.now(report)
        self.assertEqual(
            (after.approved_content, after.approved_content_sha256, after.reviewed_by),
            (report.approved_content, report.approved_content_sha256, report.reviewed_by),
        )
        # يبقى تعديل الاجتماع حتى الإصدار
        self.assertContains(self.form_page(report, self.director), SECRET)
        self.post("report_issue", report, self.director)
        issued = self.now(report)
        self.assertEqual(issued.state, ReportState.ISSUED)
        self.assertEqual(self.version_of(issued, 1).content_sha256, report.approved_content_sha256)
        self.assertEqual(self.form_page(report, self.director).status_code, 403)

    def test_approved_before_upgrade_without_snapshot(self):
        report = self.make_report(ReportState.APPROVED, **NO_PERIOD, **NO_MEETING)
        self.assertBlocked("report_issue", report, self.director, MEETING_NEEDED, ReportState.APPROVED)
        self.edit(report, self.director, FORM)
        self.post("report_issue", report, self.director)
        self.assertEqual(self.now(report).state, ReportState.ISSUED)

    def test_model_refuses_to_issue_without_meeting(self):
        """ولو تجاوز مستدعٍ `actions`؛ ونوع آخر لا يُطلب له."""
        report = self.legacy()
        report.state = ReportState.ISSUED
        with self.assertRaisesMessage(ValidationError, MEETING_NEEDED["ar"]):
            report.save()
        self.assertEqual(self.now(report).state, ReportState.APPROVED)
        report.discussion_held_on, report.discussion_attendees = NEW["discussion_held_on"], NAMES
        report.save()
        other = self.make_report(ReportState.APPROVED, report_type=ReportType.QUARTERLY, engagement=None, **NO_PERIOD, **NO_MEETING)
        other.state = ReportState.ISSUED
        other.save()
        self.assertEqual({self.now(report).state, self.now(other).state}, {ReportState.ISSUED})

    def test_issued_before_upgrade_is_corrected_without_them(self):
        report = self.make_report(ReportState.ISSUED, **NO_PERIOD, **NO_MEETING)
        self.assertEqual(self.corrected(report).discussion_held_on, None)


class EditTests(DetailsTestCase):
    def test_who_may_edit_in_each_state(self):
        """القبول 200 ثم حفظ، والرفض تحويل برسالة أو 403؛ ولا اسم في رد مرفوض ولا أثر لطلبه."""
        issuer, creator = self.issuer(), self.preparer
        self.join(self.other_auditor)
        EngagementMember.objects.filter(engagement=self.engagement, user=self.member_auditor).delete()  # خرج من الفريق
        reviewers = {self.director, self.deputy, self.division_head, self.other_head}
        everyone = (*reviewers, creator, self.other_auditor, self.member_auditor, self.viewer, issuer)
        meeting_only = {**NO_PERIOD, **{name: NEW[name] for name in MEETING}}
        cases = (
            ("مسودة", lambda: self.draft(created_by=creator), {creator, self.other_auditor}, NEW),
            ("مسودة أنشأها المدير", lambda: self.draft(created_by=self.director), {self.director, self.other_auditor}, NEW),
            ("قيد المراجعة", lambda: self.make_report(created_by=creator), {creator, self.other_auditor, *reviewers}, NEW),
            ("معتمد قبل الترقية", lambda: self.legacy(created_by=creator), {self.director, self.deputy, issuer}, meeting_only),
            ("معتمد بعدها", lambda: self.make_report(ReportState.APPROVED, created_by=creator), set(), None),
            ("صادر", lambda: self.make_report(ReportState.ISSUED, created_by=creator), set(), None),
            ("مصحّح", lambda: self.make_report(ReportState.CORRECTED, created_by=creator), set(), None),
        )
        for name, make, editors, saved in cases:
            for user in everyone:
                with self.subTest(name, user=user.username), transaction.atomic():
                    report = make()
                    if saved is None or user not in editors:
                        PeriodicReport.objects.filter(pk=report.pk).update(discussion_attendees=NAMES, discussion_held_on=NEW["discussion_held_on"])
                    before, events = details(self.now(report)), self.events("report_details_updated").count()
                    page, response = self.form_page(report, user), None
                    self.assertEqual(self.offers(EDIT, report, user), user in editors)
                    if user in editors:
                        self.assertEqual(page.status_code, 200)
                        self.assertSaved(report, saved, self.edit(report, user, FORM))
                        self.assertEqual(self.events("report_details_updated").count(), events + 1)
                    else:
                        response = self.edit(report, user, FORM)
                        for refused in (page, response):
                            self.assertEqual(refused.status_code, 403 if saved is None else 302)
                            self.assertNotIn(SECRET, refused.content.decode())
                        self.assertEqual((details(self.now(report)), self.events("report_details_updated").count()), (before, events))
                    transaction.set_rollback(True)
        for user in (self.auditee, self.sysadmin):
            for report in (self.draft(), self.legacy()):
                self.assertEqual((self.form_page(report, user).status_code, self.edit(report, user, FORM).status_code), (403, 403))

    def test_period_change_clears_review(self):
        report = self.make_report()
        self.assertSaved(report, NEW, self.edit(report, self.member_auditor, FORM))
        self.assertEqual((self.now(report).reviewed_by, self.now(report).state), (None, ReportState.UNDER_REVIEW))
        event = self.events("report_details_updated").get()
        self.assertEqual(event.detail["changed_fields"], [*PERIOD, *MEETING])
        self.assertTrue(event.detail["review_cleared"])
        # ولا مراجعة تُمسح إن لم تكن
        self.edit(report, self.member_auditor, FORM | {"covers_from": "2026/09/02"})
        self.assertFalse(self.events("report_details_updated").exclude(pk=event.pk).get().detail["review_cleared"])

    def test_meeting_change_keeps_review(self):
        report = self.make_report()
        self.edit(report, self.member_auditor, {name: FORM[name] for name in MEETING})
        self.assertEqual(self.now(report).reviewed_by, self.division_head)
        event = self.events("report_details_updated").get()
        self.assertEqual((event.detail["changed_fields"], event.detail["review_cleared"]), ([*MEETING], False))

    def test_nothing_changed_writes_nothing(self):
        report = self.make_report()
        self.assertSaved(report, REPORT_DETAILS, self.edit(report, self.member_auditor))
        self.edit(report, self.member_auditor, {"discussion_attendees": SAME["discussion_attendees"].replace("\n", "\r\n")})  # كما يرسله المتصفح
        self.assertFalse(self.events("report_details_updated").exists())

    def test_draft_may_be_saved_in_parts(self):
        report = self.draft(**NO_PERIOD, **NO_MEETING)
        empty = dict.fromkeys(FORM, "")
        period = {name: FORM[name] for name in PERIOD}
        self.assertSaved(report, {**NEW, **NO_MEETING}, self.edit(report, self.member_auditor, empty | period))
        self.assertSaved(report, {**NO_PERIOD, **NO_MEETING}, self.edit(report, self.member_auditor, empty))
        self.assertEditRefused(self.make_report(), self.member_auditor, empty, "covers_from", "مطلوب")

    def test_period_order_refused(self):
        report = self.draft()
        text = "نهاية الفترة"
        self.assertEditRefused(report, self.member_auditor, {"covers_from": "2026/11/01"}, "covers_to", text)
        self.assertContains(self.edit(report, self.member_auditor, {"covers_from": "2026/11/01"}, "en"), "The period end is before its start.")
        self.assertEditRefused(report, self.member_auditor, {"covers_to": ""}, "covers_to", "معاً")
        self.assertEditRefused(report, self.member_auditor, {"covers_from": ""}, "covers_from", "معاً")
        self.assertEditRefused(report, self.member_auditor, {"covers_from": "غداً"}, "covers_from", NOT_A_DATE)
        for values in ({"covers_from": date(2026, 11, 1)}, {"covers_from": None}, {"covers_to": None}):
            with self.subTest("القاعدة", **values), self.assertRaises(IntegrityError), transaction.atomic():
                PeriodicReport.objects.filter(pk=report.pk).update(**values)
        PeriodicReport.objects.filter(pk=report.pk).update(covers_to=REPORT_DETAILS["covers_from"])  # يوم واحد

    def test_meeting_in_the_future_refused(self):
        report = self.make_report()
        today = timezone.localdate()
        self.assertEditRefused(
            report, self.member_auditor, {"discussion_held_on": f"{today + timedelta(days=1):%Y/%m/%d}"}, "discussion_held_on", "لم يحن"
        )
        self.edit(report, self.member_auditor, {"discussion_held_on": f"{today:%Y/%m/%d}"})
        self.assertEqual(self.now(report).discussion_held_on, today)

    def test_blank_attendees_refused(self):
        report = self.make_report()
        for blank in ("", "  \r\n\t"):
            self.assertEditRefused(report, self.member_auditor, {"discussion_attendees": blank}, "discussion_attendees", "الحضور")
        self.assertEditRefused(report, self.member_auditor, {"discussion_held_on": ""}, "discussion_held_on", "الاجتماع")
        self.assertEditRefused(report, self.member_auditor, {"discussion_attendees": "س" * 2001}, "discussion_attendees", "2000")
        PeriodicReport.objects.filter(pk=report.pk).update(discussion_attendees=" \n ")  # صف لم يمر بالنموذج
        self.assertBlockedByBlank(report)

    def assertBlockedByBlank(self, report):
        self.assertFalse(self.offers("report_approve", report, self.director))
        self.assertContains(self.post("report_approve", report, self.director), MEETING_NEEDED["ar"])

    def test_model_keeps_them_after_approval(self):
        """لا يتغيران بعد الاعتماد ولو تجاوز مستدعٍ العرض؛ إلا اجتماع ما اعتُمد قبل الترقية حتى صدوره."""
        approved, issued, legacy = self.make_report(ReportState.APPROVED), self.make_report(ReportState.ISSUED), self.legacy()
        for report, names in ((approved, (*PERIOD, *MEETING)), (issued, (*PERIOD, *MEETING)), (legacy, PERIOD)):
            for name in names:
                with self.subTest(state=report.state, name=name), self.assertRaises(ValidationError):
                    row = self.now(report)
                    setattr(row, name, NEW[name])
                    row.save()
        legacy.discussion_held_on, legacy.discussion_attendees = NEW["discussion_held_on"], NAMES
        legacy.save()

    def test_audit_failure_rolls_back_details(self):
        report = self.make_report()
        with mock.patch("apps.reports.views.record", side_effect=Boom), self.assertRaises(Boom):
            self.edit(report, self.member_auditor, FORM)
        after = self.now(report)
        self.assertEqual((details(after), after.reviewed_by), (REPORT_DETAILS, self.division_head))

    def test_stale_form_does_not_overwrite_a_newer_edit(self):
        """يُرفض برسالة ومعه المحفوظ الآن وما كتبه، وحفظه بعدها مقصود."""
        mine = {"covers_to": "2026/10/30", "discussion_attendees": "ما كتبته أنا"}
        for lang, text in STALE.items():
            for label, tampered in (("قديمة", None), ("غائبة", ""), ("مزوّرة", "0" * 64)):
                with self.subTest(lang=lang, seen=label), transaction.atomic():
                    report = self.make_report()
                    opened = self.form_page(report, self.member_auditor, lang).context["form"]["seen_fingerprint"].value()
                    self.edit(report, self.division_head, {"discussion_attendees": NAMES})
                    events = AuditEvent.objects.count()
                    seen = {"seen_fingerprint": opened if tampered is None else tampered}
                    response = self.edit(report, self.member_auditor, mine | seen, lang)
                    self.assertContains(response, text)
                    self.assertContains(response, SECRET)
                    self.assertContains(response, "ما كتبته أنا")
                    self.assertContains(response, 'value="2026/10/30"')
                    now = self.now(report)
                    self.assertEqual(details(now), {**REPORT_DETAILS, "discussion_attendees": NAMES})
                    self.assertEqual((now.reviewed_by, AuditEvent.objects.count()), (self.division_head, events))
                    seen = {"seen_fingerprint": response.context["form"]["seen_fingerprint"].value()}
                    self.edit(report, self.member_auditor, mine | seen, lang)
                    self.assertEqual(self.now(report).discussion_attendees, "ما كتبته أنا")
                    transaction.set_rollback(True)

    def test_stale_form_with_what_is_saved_is_not_a_conflict(self):
        """إرسال مكرر للنموذج نفسه: المحفوظ هو ما كتبه."""
        report = self.make_report()
        once = FORM | {"seen_fingerprint": report.details_fingerprint()}
        for _press in range(2):
            self.assertSaved(report, NEW, self.edit(report, self.member_auditor, once))
        self.assertEqual(self.events("report_details_updated").count(), 1)

    def test_stale_legacy_form(self):
        """الفترة ليست فيه، والاجتماع يتبع القاعدة نفسها."""
        report = self.legacy()
        seen = {"seen_fingerprint": report.details_fingerprint()}
        self.edit(report, self.director, FORM)
        response = self.edit(report, self.issuer(), FORM | seen | {"discussion_attendees": "ما كتبته أنا"})
        self.assertContains(response, STALE["ar"])
        self.assertNotContains(response, "بداية الفترة")
        self.assertEqual(self.now(report).discussion_attendees, NAMES)

    def test_help_names_who_sees_the_attendees(self):
        for lang, text in (("ar", "وحامل صلاحية إصداره حتى يصدر"), ("en", "and until it is issued, whoever can issue it")):
            self.assertContains(self.form_page(self.legacy(), self.director, lang), text)
            self.assertNotContains(self.form_page(self.make_report(), self.director, lang), text)

    def test_page_and_form_in_both_languages(self):
        report = self.make_report()
        for lang, title, period in (("ar", "تعديل فترة التقرير والاجتماع", "فترة التقرير"), ("en", "Edit report period and meeting", "Report period")):
            with self.subTest(lang=lang):
                page = self.view(report, self.member_auditor, lang)
                self.assertIn(title, page)
                self.assertIn(f"{period}</th><td><bdi>2026/10/01</bdi> – <bdi>2026/10/31</bdi></td>", page)
                form = self.form_page(report, self.member_auditor, lang)
                self.assertContains(form, title)
                self.assertContains(form, 'value="2026/10/01"')
                self.edit(report, self.member_auditor, {"discussion_attendees": "<b>س</b>"}, lang)
                self.assertNotIn("<b>س</b>", self.view(report, self.member_auditor, lang))

    @skipUnlessDBFeature("has_select_for_update")
    def test_engagement_is_locked_before_the_report(self):
        report, client = self.make_report(), self.as_user(self.member_auditor)
        seen = report.details_fingerprint()
        with CaptureQueriesContext(connection) as captured:
            client.post(url_in("ar", f"reports:{EDIT}", report.pk), FORM | {"seen_fingerprint": seen})
        assert_rows_locked_before_first_event(self, captured)
        self.assertEqual(
            correspondence_reports.RollbackTests.locked_tables(self, captured), ["engagements_engagement", "reports_periodicreport"]
        )

    def test_rights_are_checked_on_the_locked_row(self):
        """خرج من الفريق، أو اعتُمد التقرير، بعد فتح النموذج."""
        report = self.draft(created_by=self.preparer)
        self.assertEqual(self.form_page(report, self.member_auditor).status_code, 200)
        self.leave(self.member_auditor)
        self.assertEqual(self.edit(report, self.member_auditor, FORM).status_code, 302)
        late = self.make_report()
        self.assertEqual(self.form_page(late, self.division_head).status_code, 200)
        self.post("report_approve", late, self.director)
        self.assertEqual(self.edit(late, self.division_head, FORM).status_code, 403)
        self.assertEqual((details(self.now(report)), details(self.now(late))), (REPORT_DETAILS, REPORT_DETAILS))


class PrivacyTests(DetailsTestCase):
    def sees(self, user, report):
        """الصفحة بلغتيها: الأسماء لمن يراها، وللباقين التاريخ وحده."""
        seen = set()
        for lang, recorded in (("ar", "سُجّل الاجتماع"), ("en", "Meeting recorded")):
            page = self.view(report, user, lang)
            self.assertIn("<bdi>2026/11/20</bdi>", page)
            self.assertEqual(recorded in page, SECRET not in page)
            seen.add(SECRET in page)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen, {actions.may_see_attendees(user, report)})
        return seen.pop()

    def test_attendees_hidden_from_viewer_unrelated_auditor_and_auditee(self):
        recorded = {name: NEW[name] for name in MEETING}
        former, issuer = self.preparer, self.issuer()
        self.join(former)
        cases = [self.submit(self.draft(**recorded))]
        self.leave(former)
        cases += [self.make_report(state, **recorded) for state in ReportState.values]
        for report in cases:
            with self.subTest(state=report.state):
                for user in (self.member_auditor, self.division_head, self.other_head, self.director, self.deputy):
                    self.assertTrue(self.sees(user, report), user)
                for user in (self.viewer, self.other_auditor, former, issuer):
                    self.assertFalse(self.sees(user, report), user)
                for user in (self.auditee, self.sysadmin):
                    self.assertEqual(self.as_user(user).get(url_in("ar", "reports:report_detail", report.pk)).status_code, 403)

    def test_creator_removed_from_the_team_still_sees_attendees(self):
        """منشئه من مُعدّيه ولو خرج من الفريق (§2.7)، فيراها ويعدّلها."""
        report = self.draft(created_by=self.member_auditor, discussion_attendees=NAMES, discussion_held_on=NEW["discussion_held_on"])
        self.leave(self.member_auditor)
        self.assertTrue(self.sees(self.member_auditor, report))
        self.assertContains(self.form_page(report, self.member_auditor), SECRET)
        self.assertTrue(self.sees(self.member_auditor, self.make_report(created_by=self.member_auditor, **{name: NEW[name] for name in MEETING})))

    def test_attendees_leave_no_trace_outside_the_page(self):
        """اللقطة وPDF والتنبيهات وسجل التدقيق، في الدورة كلها."""
        report = self.draft()
        self.edit(report, self.member_auditor, FORM)
        report = self.submit(report)
        self.edit(report, self.division_head, FORM | {"discussion_attendees": f"{NAMES}\nثالث"})
        self.post("report_review", report, self.division_head)
        self.post("report_approve", report, self.director)
        self.as_user(self.viewer).get(url_in("ar", "reports:report_pdf", report.pk))
        self.post("report_issue", report, self.director)
        report = self.corrected(self.now(report))
        self.assertIn(SECRET, report.discussion_attendees)
        self.assertGreaterEqual(len(self.rendered), 3)
        self.assertNotIn(SECRET, "".join(self.rendered) + str(report.approved_content))
        self.assertNotIn("discussion", str(report.approved_content))
        self.assertTrue(Notification.objects.exists())
        for model in (Notification, AuditEvent):
            self.assertNotIn(SECRET, str(list(model.objects.values())))
        self.assertIn("discussion_attendees", self.events("report_details_updated").first().detail["changed_fields"])
        for lang, label in (("ar", "تعديل فترة تقرير أو اجتماع مناقشته"), ("en", "Report period or discussion meeting edited")):
            log = self.as_user(self.director).get(url_in(lang, "auditlog:detail", self.events("report_details_updated").first().pk))
            self.assertContains(log, label)
            self.assertNotContains(log, SECRET)

    def test_issue_only_holder_sees_and_edits_legacy_meeting_only(self):
        issuer = self.issuer()
        report = self.legacy()
        self.assertEqual(self.form_page(report, issuer).status_code, 200)
        response = self.assertEditRefused(report, issuer, FORM | {"discussion_held_on": ""}, "discussion_held_on", "مطلوب")
        self.assertContains(response, SECRET)  # ما كتبه يبقى له
        self.assertNotContains(response, "covers_from")
        self.edit(report, issuer, FORM)
        self.assertTrue(self.sees(issuer, self.now(report)))
        self.assertContains(self.form_page(report, issuer), SECRET)
        self.post("report_issue", report, issuer)
        self.assertEqual(self.now(report).state, ReportState.ISSUED)
        self.assertFalse(self.sees(issuer, self.now(report)))
        for other in (self.draft(), self.make_report()):
            response = self.edit(other, issuer, FORM | {"discussion_held_on": ""})
            self.assertEqual((response.status_code, details(self.now(other))), (302, REPORT_DETAILS))
            self.assertNotIn(REPORT_DETAILS["discussion_attendees"][:10], self.view(other, issuer))


@skipUnless(connection.vendor == "postgresql", "يتطلب قفل الصفوف في PostgreSQL")
class ConcurrencyTests(preparers.SerializedReportTestCase):
    """التعديل والاعتماد والإصدار تتتابع على قفل المهمة، ويُفحص كل منها على ما تركه الأول."""

    def report(self, number, state, **fields):
        return self.make_report(number, state=state, submitted_by=self.creator, reviewed_by=self.supervisor, **fields)

    def acting(self, name, actor, report, **data):
        if name == EDIT:
            report.refresh_from_db()
            data["seen_fingerprint"] = report.details_fingerprint()
        return lambda: self.call(getattr(report_views, name), actor, report.pk, **data)

    def test_period_edit_against_approve(self):
        with self.subTest("الفترة أولاً: مُسحت المراجعة فلا اعتماد"):
            report = self.report(1, ReportState.UNDER_REVIEW)
            edit, approve = self.acting(EDIT, self.creator, report, **FORM), self.acting("report_approve", self.director, report)
            self.one_after_the_other(report_views, edit, approve)
            report.refresh_from_db()
            self.assertEqual((report.state, report.reviewed_by, details(report)), (ReportState.UNDER_REVIEW, None, NEW))
        with self.subTest("الاعتماد أولاً: لا تعديل"):
            report = self.report(2, ReportState.UNDER_REVIEW)
            edit, approve = self.acting(EDIT, self.creator, report, **FORM), self.acting("report_approve", self.director, report)
            self.one_after_the_other(report_views, approve, edit, second_is="refused")
            report.refresh_from_db()
            self.assertEqual((report.state, details(report)), (ReportState.APPROVED, REPORT_DETAILS))

    def test_meeting_edit_against_issue(self):
        open_register()
        bare = {**NO_PERIOD, "approved_by": self.director, "template_family": LEGACY_TEMPLATE}  # معتمد قبل الترقية
        fake = mock.patch("apps.reports.pdf.html_to_pdf", side_effect=correspondence_reports.fake_pdf([]))
        with TemporaryDirectory(prefix="report-meeting-") as media, override_settings(MEDIA_ROOT=media), fake:
            with self.subTest("الاجتماع أولاً: يصدر به"):
                report = self.report(1, ReportState.APPROVED, **bare, **NO_MEETING)
                edit, issue = self.acting(EDIT, self.director, report, **FORM), self.acting("report_issue", self.director, report)
                self.one_after_the_other(report_views, edit, issue)
                report.refresh_from_db()
                self.assertEqual((report.state, report.discussion_attendees), (ReportState.ISSUED, NAMES))
            with self.subTest("الإصدار أولاً: لا تعديل"):
                report = self.report(2, ReportState.APPROVED, **bare)
                edit, issue = self.acting(EDIT, self.director, report, **FORM), self.acting("report_issue", self.director, report)
                self.one_after_the_other(report_views, issue, edit, second_is="refused")
                report.refresh_from_db()
                self.assertEqual(
                    (report.state, report.discussion_attendees), (ReportState.ISSUED, REPORT_DETAILS["discussion_attendees"])
                )
