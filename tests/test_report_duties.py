"""من أرسل التقرير لا يراجعه، ولا يُعتمد رأيه المهني بعد اعتماده، ورسائل شاشة الرأي بلغة المستخدم (PRD 9.3، D-08)."""
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext

from apps.reports import actions
from apps.reports.models import AnnualAuditOpinion, PeriodicReport, ReportState, ReportType
from apps.reports.services import approve_annual_opinion
from tests.base import assert_rows_locked_before_first_event
from tests.test_correspondence_archive import DECEMBER
from tests.test_correspondence_reports import Boom, ReportTestCase, text_of
from tests.test_report_actions import url_in

OPEN = (ReportState.DRAFT, ReportState.UNDER_REVIEW)
CLOSED = (ReportState.APPROVED, ReportState.ISSUED, ReportState.CORRECTED)
OPINION_CLOSED = {
    "ar": "لا يُكتب الرأي المهني ولا يُعتمد بعد اعتماد التقرير.",
    "en": "The professional opinion cannot be written or approved after the report is approved.",
}
OPINION_APPROVED = {"ar": "الرأي المهني معتمد من قبل.", "en": "The professional opinion is already approved."}
OPINION_FROZEN = {
    "ar": "الرأي المهني المعتمد مُجمَّد ولا يقبل التعديل بعد الاعتماد.",
    "en": "The approved professional opinion is frozen and cannot be modified after approval.",
}
OPINION_MISSING = {
    "ar": "اكتب نص الرأي المهني قبل اعتماده.", "en": "Write the professional opinion before approving it."
}
OPINION_EMPTY = {"ar": "نص الرأي المهني مطلوب.", "en": "The professional opinion text is required."}
ANNUAL_ONLY = {
    "ar": "الرأي المهني المستقل للتقرير السنوي وحده.",
    "en": "The independent professional opinion applies to the annual report only.",
}
UNEXPECTED = {
    "ar": "تعذّر حفظ الرأي المهني أو اعتماده؛ أعد المحاولة، وإن تكرر فأبلغ مدير النظام.",
    "en": "The professional opinion could not be saved or approved. Try again, and tell the system administrator if it happens again.",
}
SUBMITTER = {
    "ar": "مراجع التقرير يجب أن يختلف عمّن أرسله للمراجعة (فصل المهام).",
    "en": "The report reviewer must be different from the person who submitted it for review (segregation of duties).",
}
SUBMITTER_FROZEN = "مُرسِل التقرير يُكتب مع إرساله للمراجعة وحده ولا يُعدَّل."
SUBMITTER_REQUIRED = "لا يُرسل التقرير للمراجعة دون تسجيل من أرسله."


class DutiesTestCase(ReportTestCase):
    def annual(self, state=ReportState.UNDER_REVIEW, body="رأي", approved=False):
        """تقرير سنوي في حالته ورأيه، كما قد يوجد في القاعدة قبل الترقية."""
        report = self.make_report(state, report_type=ReportType.ANNUAL_INTERNAL_AUDIT, engagement=None)
        if body is not None:
            opinion = AnnualAuditOpinion.objects.create(
                report=report, body=body, prepared_by=self.member_auditor, last_edited_by=self.member_auditor
            )
            if approved:
                AnnualAuditOpinion.objects.filter(pk=opinion.pk).update(approved_by=self.deputy, approved_at=DECEMBER)
        return report

    def post(self, lang, name, report, actor, **data):
        return self.as_user(actor).post(url_in(lang, f"reports:{name}", report.pk), data, follow=True)

    def offers(self, lang, name, report, actor):
        page = self.as_user(actor).get(url_in(lang, "reports:report_detail", report.pk)).content.decode()
        return f'"{url_in(lang, f"reports:{name}", report.pk)}"' in page

    def opinion_row(self, report):
        return AnnualAuditOpinion.objects.filter(report=report).values().first()


class OpinionStateTests(DutiesTestCase):
    def test_refused_once_the_report_is_approved(self):
        for state in CLOSED:
            report = self.annual(state)
            before = self.opinion_row(report)
            for lang, message in OPINION_CLOSED.items():
                with self.subTest(state=state, lang=lang):
                    self.assertFalse(self.offers(lang, "annual_opinion_approve", report, self.director))
                    self.assertContains(self.post(lang, "annual_opinion_approve", report, self.director), message)
                    self.assertEqual(self.opinion_row(report), before)
        self.assertFalse(self.events("annual_opinion_approved").exists())

    def test_allowed_while_draft_or_under_review(self):
        for state in OPEN:
            for lang in ("ar", "en"):
                with self.subTest(state=state, lang=lang):
                    report = self.annual(state)
                    self.assertTrue(self.offers(lang, "annual_opinion_approve", report, self.director))
                    self.post(lang, "annual_opinion_approve", report, self.director)
                    self.assertEqual(self.opinion_row(report)["approved_by_id"], self.director.pk)

    def test_state_is_read_from_the_locked_report(self):
        stale = self.annual()
        PeriodicReport.objects.filter(pk=stale.pk).update(state=ReportState.ISSUED)
        # بلا فحص النموذج: الخدمة نفسها تقرأ الصف المقفل
        with mock.patch.object(AnnualAuditOpinion, "save"), self.assertRaisesMessage(ValidationError, OPINION_CLOSED["ar"]):
            approve_annual_opinion(stale, self.director)
        self.assertIsNone(self.opinion_row(stale)["approved_at"])

    @skipUnlessDBFeature("has_select_for_update")
    def test_report_is_locked_before_the_opinion(self):
        report, client = self.annual(), self.as_user(self.director)
        with CaptureQueriesContext(connection) as captured:
            client.post(url_in("ar", "reports:annual_opinion_approve", report.pk))
        assert_rows_locked_before_first_event(self, captured)
        locks = [query["sql"] for query in captured.captured_queries if " FOR UPDATE" in query["sql"]]
        tables = [table for sql in locks for table in ("reports_periodicreport", "reports_annualauditopinion") if f'FROM "{table}"' in sql]
        self.assertEqual(tables, ["reports_periodicreport", "reports_annualauditopinion"])

    def test_model_refuses_approval_whatever_the_caller(self):
        for state in CLOSED:
            with self.subTest(state=state, how="تعديل"):
                opinion = AnnualAuditOpinion.objects.get(report=self.annual(state))
                opinion.approved_by, opinion.approved_at = self.director, DECEMBER
                with self.assertRaisesMessage(ValidationError, OPINION_CLOSED["ar"]):
                    opinion.save()
            with self.subTest(state=state, how="إنشاء"), self.assertRaisesMessage(ValidationError, OPINION_CLOSED["ar"]):
                AnnualAuditOpinion.objects.create(
                    report=self.annual(state, body=None), body="رأي", prepared_by=self.member_auditor,
                    approved_by=self.director, approved_at=DECEMBER,
                )

    def test_opinion_approved_before_is_untouched(self):
        for state in (*OPEN, *CLOSED):
            with self.subTest(state=state):
                report = self.annual(state, approved=True)
                before = self.opinion_row(report)
                self.post("ar", "annual_opinion_approve", report, self.director)
                self.assertEqual(self.opinion_row(report), before)
                AnnualAuditOpinion.objects.get(report=report).save()  # حفظ بلا تغيير يبقى مقبولاً
                self.assertEqual(self.opinion_row(report)["approved_at"], DECEMBER)


class OpinionMessageTests(DutiesTestCase):
    def test_every_known_refusal_has_its_own_text(self):
        quarterly = self.make_report(report_type=ReportType.QUARTERLY, engagement=None)
        cases = (
            ("annual_opinion_write", self.annual(ReportState.ISSUED), {"body": "نص"}, OPINION_CLOSED),
            ("annual_opinion_write", self.annual(approved=True), {"body": "نص"}, OPINION_FROZEN),
            ("annual_opinion_write", self.annual(), {"body": "  "}, OPINION_EMPTY),
            ("annual_opinion_approve", self.annual(approved=True), {}, OPINION_APPROVED),
            ("annual_opinion_approve", self.annual(body=None), {}, OPINION_MISSING),
            ("annual_opinion_approve", quarterly, {}, ANNUAL_ONLY),
        )
        for name, report, data, expected in cases:
            for lang, message in expected.items():
                with self.subTest(name=name, lang=lang, message=message):
                    self.assertIn(message, text_of(self.post(lang, name, report, self.director, **data).content.decode()))

    def test_unexpected_error_never_reaches_the_user(self):
        report = self.annual()
        for name, service in (("write", "save"), ("approve", "approve")):
            for lang, message in UNEXPECTED.items():
                with (
                    self.subTest(name=name, lang=lang),
                    mock.patch(f"apps.reports.views.{service}_annual_opinion", side_effect=ValueError("raw internal text")),
                    self.assertLogs("apps.reports.views", "ERROR"),
                ):
                    response = self.post(lang, f"annual_opinion_{name}", report, self.director, body="نص")
                    self.assertContains(response, message)
                    self.assertNotContains(response, "raw internal text")

    def test_nul_character_is_refused_or_stored_without_an_error_page(self):
        for lang, message in UNEXPECTED.items():
            with self.subTest(lang=lang):
                report = self.annual()
                before = self.opinion_row(report)
                response = self.post(lang, "annual_opinion_write", report, self.director, body="نص\x00")
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "NUL")
                if connection.vendor == "postgresql":  # القاعدة ترفض المحرف؛ وSQLite تحفظه
                    self.assertContains(response, message)
                    self.assertEqual(self.opinion_row(report), before)


class SubmitterTests(DutiesTestCase):
    def submitted(self, actor):
        report = self.make_report(ReportState.DRAFT)
        self.post("ar", "report_submit_review", report, actor)
        report = self.now(report)
        self.assertEqual((report.state, report.submitted_by), (ReportState.UNDER_REVIEW, actor))
        return report

    def test_submitter_is_stored_with_its_event(self):
        report = self.submitted(self.director)
        self.assertEqual(self.events("report_submitted_review").get(object_id=str(report.pk)).actor, self.director)
        draft = self.make_report(ReportState.DRAFT)
        with mock.patch("apps.reports.views.record", side_effect=Boom), self.assertRaises(Boom):
            self.post("ar", "report_submit_review", draft, self.director)
        self.assertEqual((self.now(draft).state, self.now(draft).submitted_by), (ReportState.DRAFT, None))

    def test_submitter_does_not_review(self):
        report = self.submitted(self.director)
        for lang, message in SUBMITTER.items():
            with self.subTest(lang=lang):
                self.assertFalse(self.offers(lang, "report_review", report, self.director))
                self.assertTrue(self.offers(lang, "report_review", report, self.deputy))
                self.assertContains(self.post(lang, "report_review", report, self.director), message)
                self.assertIsNone(self.now(report).reviewed_by)
        self.assertFalse(self.events("report_reviewed").exists())
        self.post("ar", "report_review", report, self.deputy)
        self.assertEqual(self.now(report).reviewed_by, self.deputy)

    def test_only_the_last_submitter_counts(self):
        report = self.submitted(self.director)
        self.post("ar", "report_return_draft", report, self.division_head)
        self.post("ar", "report_submit_review", report, self.deputy)
        self.assertEqual(self.now(report).submitted_by, self.deputy)
        self.assertContains(self.post("ar", "report_review", report, self.deputy), SUBMITTER["ar"])
        self.assertIsNone(self.now(report).reviewed_by)
        self.post("ar", "report_review", report, self.director)
        self.assertEqual(self.now(report).reviewed_by, self.director)

    def test_report_submitted_before_the_upgrade_keeps_the_old_rule(self):
        report = self.make_report()
        PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=None)
        self.assertIsNone(self.now(report).submitted_by)
        self.assertTrue(self.offers("ar", "report_review", report, self.director))
        self.post("ar", "report_review", report, self.director)
        self.assertEqual(self.now(report).reviewed_by, self.director)

    def test_submitter_may_still_approve(self):
        report = self.submitted(self.director)
        self.post("ar", "report_review", report, self.division_head)
        self.assertTrue(self.offers("ar", "report_approve", report, self.director))
        self.post("ar", "report_approve", report, self.director)
        self.assertEqual((self.now(report).state, self.now(report).approved_by), (ReportState.APPROVED, self.director))

    def test_model_refuses_even_if_the_shared_check_is_bypassed(self):
        report = self.submitted(self.director)
        with mock.patch.object(actions, "refusal", return_value=None):
            self.assertContains(self.post("ar", "report_review", report, self.director), SUBMITTER["ar"])
        self.assertIsNone(self.now(report).reviewed_by)
        draft = self.make_report(ReportState.DRAFT)
        draft.state, draft.submitted_by, draft.reviewed_by = ReportState.UNDER_REVIEW, self.director, self.director
        with self.assertRaisesMessage(ValidationError, SUBMITTER["ar"]):
            draft.save()

    def assertSaveRefused(self, report, message):
        with self.assertRaisesMessage(ValidationError, message):
            report.save()

    def test_model_writes_the_submitter_with_the_submission_only(self):
        for state in (ReportState.DRAFT, ReportState.UNDER_REVIEW, *CLOSED):
            for old, new in ((None, self.deputy), (self.director, self.deputy), (self.director, None)):
                with self.subTest(state=state, old=old, new=new):
                    report = self.make_report(state)
                    PeriodicReport.objects.filter(pk=report.pk).update(submitted_by=old)
                    report = self.now(report)
                    report.submitted_by = new
                    self.assertSaveRefused(report, SUBMITTER_FROZEN)
                    self.assertEqual(self.now(report).submitted_by, old)
                    self.now(report).save()  # حفظ بلا تغييره يبقى مقبولاً

    def test_model_refuses_a_new_submitter_with_any_other_transition(self):
        report = self.submitted(self.director)
        report.state, report.submitted_by = ReportState.DRAFT, self.deputy
        self.assertSaveRefused(report, SUBMITTER_FROZEN)
        report = self.now(report)
        report.reviewed_by = self.division_head
        report.save()
        report.state, report.approved_by, report.submitted_by = ReportState.APPROVED, self.director, self.deputy
        self.assertSaveRefused(report, SUBMITTER_FROZEN)
        self.assertEqual((self.now(report).state, self.now(report).submitted_by), (ReportState.UNDER_REVIEW, self.director))

    def test_model_requires_the_submitter_on_submission(self):
        draft = self.make_report(ReportState.DRAFT)
        draft.state = ReportState.UNDER_REVIEW
        self.assertSaveRefused(draft, SUBMITTER_REQUIRED)
        self.assertEqual(self.now(draft).state, ReportState.DRAFT)
        draft.submitted_by = self.director
        draft.save()
        self.assertEqual((self.now(draft).state, self.now(draft).submitted_by), (ReportState.UNDER_REVIEW, self.director))

    def test_model_refuses_a_report_created_under_review_without_its_submitter(self):
        values = {"report_type": ReportType.QUARTERLY, "period_year": 2026, "period_quarter": "q1", "created_by": self.member_auditor}
        with self.assertRaisesMessage(ValidationError, SUBMITTER_REQUIRED):
            PeriodicReport.objects.create(**values, report_number=901, state=ReportState.UNDER_REVIEW)
        self.assertFalse(PeriodicReport.objects.filter(report_number=901).exists())
        PeriodicReport.objects.create(**values, report_number=902, state=ReportState.UNDER_REVIEW, submitted_by=self.director)

    def test_partial_save_cannot_submit_without_storing_the_submitter(self):
        for fields in (["state"], ["submitted_by"], ["state", "updated_at"]):
            with self.subTest(fields=fields):
                draft = self.make_report(ReportState.DRAFT)
                draft.state, draft.submitted_by = ReportState.UNDER_REVIEW, self.director
                with self.assertRaisesMessage(ValidationError, SUBMITTER_REQUIRED):
                    draft.save(update_fields=fields)
                self.assertEqual((self.now(draft).state, self.now(draft).submitted_by), (ReportState.DRAFT, None))
        for field in ("submitted_by", "submitted_by_id"):
            with self.subTest(field=field):
                draft = self.make_report(ReportState.DRAFT)
                draft.state, draft.submitted_by = ReportState.UNDER_REVIEW, self.director
                draft.save(update_fields=["state", field])
                self.assertEqual((self.now(draft).state, self.now(draft).submitted_by), (ReportState.UNDER_REVIEW, self.director))
