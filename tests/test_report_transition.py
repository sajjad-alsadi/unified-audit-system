"""كل صف من جدول «التقارير القائمة عند تشغيل الميزة» (docs/specs/correspondence.md §12.3) من حاله عند الترقية إلى إصداره أو تصحيحه.

كل اختبار يفحص أعمدة صفه الثلاثة: القالب، والفترة والاجتماع، والرقم. التقارير تُدرج كما تتركها هجرات 0011–0014،
وصحة ما تكتبه الهجرات نفسها في `test_report_preparers` و`test_report_template_v2`.
"""
from apps.correspondence.models import Entry
from apps.findings.models import Finding
from apps.reports.models import PeriodicReport, ReportPreparer, ReportState
from tests.base import REPORT_DETAILS
from tests.test_correspondence_reports import text_of
from tests.test_report_period_meeting import FORM, MEETING_NEEDED, NO_MEETING, NO_PERIOD, PERIOD_NEEDED
from tests.test_report_template_v2 import FormTestCase

AT_UPGRADE = {**NO_PERIOD, **NO_MEETING}
MEETING_ONLY = {name: FORM[name] for name in NO_MEETING}


class TransitionTests(FormTestCase):
    def setUp(self):
        super().setUp()
        self.finding()

    def assertRefused(self, name, report, actor, message):
        before = self.now(report).state
        self.assertContains(self.post(name, report, actor), message["ar"])
        self.assertEqual(self.now(report).state, before)

    def assertIssuedAs(self, report, number, is_form):
        report = self.now(report)
        self.assertEqual((report.state, report.official_reference), (ReportState.ISSUED, number))
        self.assertEqual(self.entry_of(report).number, int(number.rsplit("/", 1)[1]))
        (self.assertForm if is_form else self.assertOld)(self.rendered[-1])
        self.assertIn(number, text_of(self.rendered[-1]))

    def approve_and_issue(self, report):
        self.post("report_approve", report, self.director)
        self.post("report_issue", report, self.director)

    def test_draft(self):
        report = self.draft(**AT_UPGRADE)
        self.assertRefused("report_submit_review", report, self.member_auditor, PERIOD_NEEDED)
        self.edit(report, self.member_auditor, {name: "" for name in NO_MEETING})
        self.submit(report)
        self.post("report_review", report, self.division_head)
        self.assertRefused("report_approve", report, self.director, MEETING_NEEDED)
        self.edit(report, self.member_auditor)
        self.approve_and_issue(report)  # الاجتماع خارج المحتوى المراجَع، فلا تُعاد مراجعته
        self.assertIssuedAs(report, "4/1/40", is_form=True)

    def test_under_review(self):
        """يكملهما المراجع أو المُعدّ، وتُعاد مراجعته لأن الفترة من المحتوى المراجَع."""
        for number, actor in ((40, self.division_head), (41, self.member_auditor)):
            with self.subTest(actor=actor.username):
                report = self.make_report(**AT_UPGRADE)
                ReportPreparer.objects.create(report=report, user=self.member_auditor, position=1)
                self.assertRefused("report_approve", report, self.director, PERIOD_NEEDED)
                self.edit(report, actor, FORM)
                self.post("report_review", report, self.division_head)
                self.approve_and_issue(report)
                self.assertIssuedAs(report, f"4/1/{number}", is_form=True)
                self.assertIn("2026/09/01", self.rendered[-1])
                self.assertIn(">\u2066member_auditor\u2069<", self.rendered[-1])

    def approved_at_upgrade(self, report):
        self.assertRefused("report_issue", report, self.director, MEETING_NEEDED)
        Finding.objects.update(title_ar="عنوان بعد التعديل")
        self.assertNotContains(self.form_page(report, self.director), 'name="covers_from"')
        self.edit(report, self.director, MEETING_ONLY)
        self.post("report_issue", report, self.director)
        self.assertIssuedAs(report, "4/1/40", is_form=False)
        self.assertIsNone(self.now(report).covers_from)

    def test_approved_with_snapshot(self):
        report = self.legacy()
        self.approved_at_upgrade(report)
        self.assertIn("عنوان الملاحظة الأولى", self.rendered[-1])
        self.assertEqual(self.version_of(report, 1).content_sha256, report.approved_content_sha256)

    def test_approved_without_snapshot(self):
        self.approved_at_upgrade(self.make_report(ReportState.APPROVED, **AT_UPGRADE))
        self.assertIn("عنوان بعد التعديل", self.rendered[-1])

    def test_issued_or_corrected(self):
        """ما صدر من السجل قبل القالب الجديد، وما صدر قبل السجل: تصحيحان لكل منهما."""
        numbered = self.legacy(**{name: REPORT_DETAILS[name] for name in NO_MEETING})
        self.post("report_issue", numbered, self.director)
        PeriodicReport.objects.filter(pk=numbered.pk).update(**NO_MEETING)  # لم يكن في 0.27.0
        before_register = self.make_report(ReportState.ISSUED, report_number=77, **AT_UPGRADE)
        entries = (Entry.objects.count(), self.last_number())
        for report, printed, official in ((numbered, "4/1/40", "4/1/40"), (before_register, "2026/77", "")):
            for _again in range(2):
                with self.subTest(number=printed, state=self.now(report).state):
                    self.corrected(report)
                    self.assertOld(self.rendered[-1])
                    self.assertIn(f"رقم التقرير: {printed}", text_of(self.rendered[-1]))
                    after = self.now(report)
                    self.assertEqual((after.official_reference, after.covers_from, after.discussion_held_on), (official, None, None))
                    self.assertEqual((Entry.objects.count(), self.last_number()), entries)
