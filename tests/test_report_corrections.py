"""اعتماد تصحيح التقرير قبل صدوره (PRD 9.3 وس4.4؛ docs/specs/reporting.md §2.8، docs/specs/correspondence.md §12.1 والمعيار 19).

الترتيبان في كل سباق يُفرضان بـ`wait_until_blocked`، والرفض في القاعدة يُثبت بـSQL مباشر يتجاوز النموذج.
"""
import importlib
import re
import tempfile
from html import unescape
from types import SimpleNamespace
from unittest import mock, skipUnless

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, models, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.test import SimpleTestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import Permission, Role, RolePermission, User, UserPermission
from apps.auditlog.models import AuditEvent
from apps.findings.models import Finding
from apps.notifications.models import Event, Notification
from apps.planning.models import AnnualPlan, PlanStatus
from apps.reports import corrections
from apps.reports import pdf as pdf_service
from apps.reports import views as report_views
from apps.reports.models import (
    AnnualAuditOpinion,
    CorrectionStatus,
    PeriodicReport,
    ReportCorrection,
    ReportDistribution,
    ReportPreparer,
    ReportState,
    ReportType,
)
from apps.settings_i18n.models import SystemSettings
from tests.base import assert_rows_locked_before_first_event, enable_mfa, make_user, open_register
from tests.test_correspondence_archive import DECEMBER, JANUARY
from tests.test_correspondence_outgoing import IP
from tests.test_correspondence_postgres import SqlTestCase
from tests.test_correspondence_reports import Boom, text_of
from tests.test_report_actions import url_in
from tests.test_report_preparers import SerializedReportTestCase
from tests.test_report_template_v2 import FormTestCase, lay_out, with_weasyprint

on_postgres = skipUnless(connection.vendor == "postgresql", "المحفِّزات والأقفال في PostgreSQL وحدها")
migration = importlib.import_module("apps.reports.migrations.0015_report_corrections")
events_migration = importlib.import_module("apps.notifications.migrations.0011_report_correction_events")

TABLE = migration.TABLE
REASON = "تصويب جدول الملاحظات"
REFUSAL = "الجدول المصوَّب ناقص"
WATERMARK = re.compile(r'<div class="(?:wm|watermark)">[^<]*</div>')
NO_APPROVER = "لا يوجد من يعتمد التصحيح"
DECISIONS = ("correction_approve", "correction_reject", "correction_withdraw")


class CorrectionTestCase(FormTestCase):
    """تقرير صادر اعتمده المدير، يصحّحه المدير ويعتمد التصحيح معاونه ما لم يُذكر غيرهما."""

    def propose(self, report, actor=None, reason=REASON):
        self.go("report_correct", report, actor, reason=reason)
        return ReportCorrection.objects.get(report=report, status=CorrectionStatus.PENDING)

    def decide(self, name, correction, actor=None, lang="ar", **data):
        return self.as_user(actor or self.deputy).post(url_in(lang, f"reports:correction_{name}", correction.pk), data, follow=True)

    def look(self, correction, actor=None):
        return self.as_user(actor or self.deputy).get(reverse("reports:correction_preview", args=[correction.pk]), follow=True)

    def old_issued(self):
        """اعتُمد قبل القالب الجديد، ثم صدر من بياناته."""
        report = self.make_report(ReportState.APPROVED)
        self.go("report_issue", report)
        return self.now(report)

    def annual_issued(self):
        report = self.make_report(ReportState.APPROVED, report_type=ReportType.ANNUAL_INTERNAL_AUDIT, engagement=None)
        AnnualAuditOpinion.objects.bulk_create([AnnualAuditOpinion(
            report=report, body="رأي مهني", prepared_by=self.member_auditor, last_edited_by=self.member_auditor,
            approved_by=self.director, approved_at=DECEMBER,
        )])
        self.go("report_issue", report)
        return self.now(report)

    def make_blind(self, user):
        """دور يعتمد التقارير ولا يراها."""
        role = Role.objects.create(code="blind", name_ar="معتمد لا يرى")
        RolePermission.objects.create(role=role, permission=Permission.objects.get(code="report.approve"))
        User.objects.filter(pk=user.pk).update(role=role)

    def three_templates(self):
        return {"v2": self.issued_report(), "legacy": self.old_issued(), "annual": self.annual_issued()}

    def tamper_correction(self, correction, **changes):
        """عبث في القاعدة من مالك الجدول."""
        rows = models.QuerySet(ReportCorrection).filter(pk=correction.pk)
        if connection.vendor != "postgresql":
            return rows.update(**changes)
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL session_replication_role = replica")
            rows.update(**changes)
            cursor.execute("SET LOCAL session_replication_role = origin")

    def assertStillPending(self, report, correction, versions=1):
        """لا نسخة ولا حالة جديدة ولا قرار، والتقرير على حاله."""
        report, correction = self.now(report), self.now(correction)
        self.assertEqual((correction.status, correction.decided_by, correction.version), ("pending", None, None))
        self.assertEqual((report.state, report.versions.count()), (ReportState.ISSUED if versions == 1 else ReportState.CORRECTED, versions))


class SubmissionTests(CorrectionTestCase):
    def test_original_stays_current_until_approval(self):
        report = self.issued_report()
        first, files = self.version_of(report, 1), self.stored()
        correction = self.propose(report)
        self.assertStillPending(report, correction)
        self.assertEqual((self.stored(), self.events("report_corrected").count()), (files, 0))
        self.assertEqual((correction.reason, correction.submitted_by, correction.submitted_at), (REASON, self.director, DECEMBER))
        self.assertEqual(correction.content_sha256, pdf_service.snapshot_sha256(correction.content))
        shown = self.as_user(self.viewer).get(reverse("reports:report_pdf", args=[report.pk]))
        self.assertIn('filename="4-1-40-2026.pdf"', shown["Content-Disposition"])
        self.go("report_distribute", report, recipient_entity="compliance", channel="تسليم مباشر", distributed_on="2026/12/20")
        self.assertEqual(ReportDistribution.objects.get().version, first)
        self.decide("approve", correction)
        report, correction = self.now(report), self.now(correction)
        self.assertEqual((report.state, report.versions.count()), (ReportState.CORRECTED, 2))
        self.assertEqual((correction.status, correction.decided_by, correction.decided_at), ("approved", self.deputy, DECEMBER))
        self.assertEqual(correction.version, self.version_of(report, 2))
        self.assertEqual((correction.version.correction_reason, correction.version.is_watermarked), (REASON, False))
        self.assertEqual(self.now(first).sha256, first.sha256)

    def test_old_route_issues_nothing(self):
        for name, report in self.three_templates().items():
            with self.subTest(name):
                printed = len(self.rendered)
                self.assertContains(self.go("report_correct", report, reason=REASON), "قُدّم التصحيح")
                self.assertStillPending(report, report.corrections.get())
                self.assertEqual(len(self.rendered), printed)
        self.assertFalse(self.events("report_corrected").exists() or self.events("entry_report_corrected").exists())

    def test_reason_is_required_and_bounded(self):
        report = self.issued_report()
        for reason, message in (("", "سبب التصحيح مطلوب"), (" \n ", "سبب التصحيح مطلوب"), ("س" * 501, "500"), ("س\x00", "")):
            with self.subTest(reason=reason[:5]):
                self.assertContains(self.go("report_correct", report, reason=reason), message)
                self.assertFalse(report.corrections.exists())
        self.propose(report, reason="س" * 500)

    def test_blank_reason_is_refused_by_the_service(self):
        report = self.issued_report()
        for reason in ("", " \n\t "):
            with self.subTest(reason=reason):
                with self.assertRaisesMessage(ValidationError, "سبب التصحيح مطلوب."):
                    corrections.submit(report.pk, reason, actor=self.director, ip=IP)
                self.assertFalse(report.corrections.exists())

    def test_one_pending(self):
        report = self.issued_report()
        correction = self.propose(report)
        for actor in (self.director, self.deputy):
            self.assertContains(self.go("report_correct", report, actor, reason="آخر"), "ينتظر القرار")
        self.assertEqual(report.corrections.get(), correction)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReportCorrection.objects.create(
                report=report, reason="آخر", submitted_by=self.deputy, content={}, content_sha256="0", base_version_no=1
            )

    def test_no_possible_approver_refused_at_submit(self):
        report = self.issued_report()

        def refused(actor=None):
            response = self.go("report_correct", report, actor, reason=REASON)
            self.assertContains(response, NO_APPROVER)
            self.assertFalse(ReportCorrection.objects.exists())
            self.assertNotIn(f'"{reverse("reports:report_correct", args=[report.pk])}"', self.page(report, actor).content.decode())
            self.assertContains(self.page(report, actor), NO_APPROVER)
            self.assertNotContains(self.page(report, self.viewer), NO_APPROVER)

        for change in ({"is_active": False}, {"is_deleted": True}, {"head_title": ""}):
            with self.subTest(change), transaction.atomic():
                User.objects.filter(pk=self.deputy.pk).update(**change)
                refused()
                transaction.set_rollback(True)
        with self.subTest("المعاون لا يرى التقارير"), transaction.atomic():
            self.make_blind(self.deputy)
            refused()
            transaction.set_rollback(True)
        with self.subTest("المعاون أعدّه سابقاً"), transaction.atomic():
            ReportPreparer.objects.create(report=report, user=self.deputy)
            refused()
            transaction.set_rollback(True)
        with self.subTest("والمعاون يقدّمه ولا مدير"), transaction.atomic():
            User.objects.filter(pk=self.director.pk).update(is_active=False)
            refused(self.deputy)
            transaction.set_rollback(True)
        self.propose(report)

    def test_only_an_issued_report_is_corrected(self):
        for state in (ReportState.DRAFT, ReportState.UNDER_REVIEW, ReportState.APPROVED):
            with self.subTest(state):
                self.assertEqual(self.go("report_correct", self.make_report(state), reason=REASON).status_code, 403)
        for user in (self.division_head, self.member_auditor, self.viewer, self.auditee):
            with self.subTest(user.username):
                self.assertEqual(self.go("report_correct", self.issued_report(), user, reason=REASON).status_code, 403)
        self.assertFalse(ReportCorrection.objects.exists())

    def test_hash_mismatch_refused_and_recorded(self):
        with self.subTest("لقطة الأصل عند التقديم"):
            report = self.issued_report()
            self.tamper(report, approved_content={**report.approved_content, "findings": [{}]})
            self.assertBlockedFor("report_correct", self.now(report), "approved_content_mismatch")
            self.assertFalse(report.corrections.exists())
        for name, reason in (("original", "approved_content_mismatch"), ("correction", "correction_content_mismatch")):
            with self.subTest(name):
                report = self.issued_report()
                correction = self.propose(report)
                if name == "original":
                    self.tamper(report, approved_content={**report.approved_content, "findings": [{}]})
                else:
                    self.tamper_correction(correction, content={**correction.content, "footer": "مدسوس"})
                files, printed = self.stored(), len(self.rendered)
                self.assertContains(self.decide("approve", correction), "أُوقف التصحيح")
                self.assertStillPending(report, correction)
                self.assertEqual((self.stored(), len(self.rendered)), (files, printed))
                event = self.events("report_issue_blocked").get(object_id=str(report.pk))
                self.assertEqual((event.detail["reason"], event.detail["correction_id"]), (reason, str(correction.pk)))
                self.assertContains(self.look(correction), "لا يمكن عرضه")
                self.assertEqual(len(self.rendered), printed)

    def test_schema_of_the_stored_content_is_checked(self):
        report = self.issued_report()
        correction = self.propose(report)
        content = {**correction.content, "schema": 1}
        self.tamper_correction(correction, content=content, content_sha256=pdf_service.snapshot_sha256(content))
        self.decide("approve", correction)
        self.assertEqual(self.events("report_issue_blocked").get().detail["reason"], "correction_content_schema_mismatch")
        self.assertStillPending(report, correction)


class DecisionTests(CorrectionTestCase):
    def test_submitter_and_preparers_cannot_approve(self):
        report = self.issued_report()
        former = make_user("former", "head", head_title="deputy")
        enable_mfa(former)
        ReportPreparer.objects.create(report=report, user=former)
        correction = self.propose(report)
        for user, message in ((self.director, "عن مقدّمه"), (former, "مُعدّي التقرير")):
            for name in ("approve", "reject"):
                with self.subTest(user=user.username, name=name):
                    self.assertContains(self.decide(name, correction, user, reason=REFUSAL), message)
                    self.assertStillPending(report, correction)
        for user in (self.division_head, self.member_auditor, self.viewer, self.auditee):
            for name in ("approve", "reject"):
                with self.subTest(user=user.username, name=name):
                    self.assertEqual(self.decide(name, correction, user, reason=REFUSAL).status_code, 403)
        self.assertStillPending(report, correction)

    def test_original_reviewer_may_approve_former_preparer_may_not(self):
        report = self.make_report()
        PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=self.deputy)
        self.go("report_approve", report)
        self.go("report_issue", report)
        report = self.now(report)
        correction = self.propose(report)
        self.assertIsNotNone(report.approver_problem(self.deputy.pk))  # قاعدة الأصل تمنع مراجعه، وقاعدة التصحيح لا
        self.assertIsNone(corrections.approver_problem(report, self.director.pk, self.deputy))
        ReportPreparer.objects.create(report=report, user=self.deputy)
        self.decide("approve", correction)
        self.assertStillPending(report, correction)
        with self.subTest("ومعتمد الأصل يعتمد ما قدّمه غيره"):
            other = self.issued_report()
            by_deputy = self.propose(other, self.deputy)
            self.decide("approve", by_deputy, self.director)
            self.assertEqual(self.now(by_deputy).status, "approved")

    def test_approver_rule(self):
        report = self.issued_report()
        by = lambda user: corrections.approver_problem(report, self.director.pk, User.objects.get(pk=user.pk))  # noqa: E731
        self.assertIsNone(by(self.deputy))
        for user in (self.director, self.member_auditor, self.division_head, self.viewer):
            self.assertIsNotNone(by(user), user.username)
        with self.subTest("يعتمد التقارير ولا يراها"), transaction.atomic():
            self.make_blind(self.deputy)
            self.assertIsNotNone(by(self.deputy))
            transaction.set_rollback(True)
        for change in ({"is_active": False}, {"is_deleted": True}, {"head_title": ""}):
            with self.subTest(change), transaction.atomic():
                User.objects.filter(pk=self.deputy.pk).update(**change)
                self.assertIsNotNone(by(self.deputy))
                transaction.set_rollback(True)

    def test_untitled_head_sees_why_and_is_refused(self):
        report = self.issued_report()
        correction = self.propose(report)
        self.set_title(self.deputy, "")
        page = self.page(report, self.deputy)
        self.assertContains(page, "غير محددة (مدير القسم أو معاونه)")
        self.assertNotContains(page, reverse("reports:correction_approve", args=[correction.pk]))
        self.decide("approve", correction)
        self.assertStillPending(report, correction)

    def test_rejected_then_resubmitted(self):
        report = self.issued_report()
        correction = self.propose(report)
        for blank in ("", "  "):
            self.assertContains(self.decide("reject", correction, reason=blank), "سبب الرفض إلزامي")
            self.assertStillPending(report, correction)
        self.decide("reject", correction, reason=f" {REFUSAL} ")
        correction = self.now(correction)
        self.assertEqual((correction.status, correction.decided_by, correction.rejection_reason), ("rejected", self.deputy, REFUSAL))
        self.assertEqual((self.now(report).state, report.versions.count()), (ReportState.ISSUED, 1))
        self.assertContains(self.page(report, self.viewer), REFUSAL)
        again = self.propose(report, reason="تصويب ثانٍ")
        self.decide("approve", again)
        self.assertEqual(self.now(again).version.version_no, 2)
        self.assertEqual(self.now(correction).status, "rejected")

    def test_withdraw_by_submitter_only(self):
        report = self.issued_report()
        correction = self.propose(report)
        self.assertContains(self.decide("withdraw", correction, self.deputy), "لا يسحب التصحيح إلا مقدّمه")
        self.assertStillPending(report, correction)
        self.assertEqual(self.decide("withdraw", correction, self.viewer).status_code, 403)
        self.decide("withdraw", correction, self.director)
        correction = self.now(correction)
        self.assertEqual((correction.status, correction.decided_by, correction.version), ("withdrawn", self.director, None))
        self.assertEqual((self.now(report).state, report.versions.count()), (ReportState.ISSUED, 1))
        self.propose(report)

    def test_a_decision_is_final(self):
        report = self.issued_report()
        for ending, actor in (("approve", self.deputy), ("reject", self.deputy), ("withdraw", self.director)):
            correction = self.propose(report)
            self.decide(ending, correction, actor, reason=REFUSAL)
            before = models.QuerySet(ReportCorrection).filter(pk=correction.pk).values().get()
            versions = report.versions.count()
            for name, again in (("approve", self.deputy), ("reject", self.deputy), ("withdraw", self.director)):
                with self.subTest(ending=ending, then=name):
                    self.assertContains(self.decide(name, correction, again, reason="آخر"), "قُرِّر في هذا التصحيح")
                    self.assertEqual(models.QuerySet(ReportCorrection).filter(pk=correction.pk).values().get(), before)
            self.assertEqual(report.versions.count(), versions)
            self.assertEqual(self.look(correction).status_code, 404)

    def test_pdf_failure_keeps_pending(self):
        for name, report in self.three_templates().items():
            correction, files = self.propose(report), self.stored()
            with self.subTest(name), mock.patch("apps.reports.pdf.html_to_pdf", side_effect=Boom), self.assertRaises(Boom):
                self.decide("approve", correction)
            self.assertStillPending(report, correction)
            self.assertEqual((self.stored(), self.events("report_corrected").count()), (files, 0))

    def test_failure_after_the_file_leaves_nothing(self):
        report = self.issued_report()
        correction, files = self.propose(report), self.stored()
        for target in (
            "apps.reports.corrections.record", "apps.correspondence.common.auditlog.record",
            "apps.notifications.service.notify_report_correction_decided",
        ):
            with self.subTest(target), mock.patch(target, side_effect=Boom), self.assertRaises(Boom):
                self.decide("approve", correction)
            self.assertStillPending(report, correction)
            self.assertEqual(self.stored(), files)

    def test_entry_returns_from_archive_on_approval_not_submission(self):
        report = self.issued_report()
        self.sign_version(report, 1)
        self.at(JANUARY)
        entry = self.entry_of(report)
        correction = self.propose(report)
        self.assertEqual(self.groups(), {entry.pk: "archived"})
        self.assertFalse(self.is_awaiting(report))
        self.decide("reject", correction, reason=REFUSAL)
        self.assertEqual(self.groups(), {entry.pk: "archived"})
        self.decide("approve", self.propose(report))
        self.assertEqual(self.groups(), {entry.pk: "open_from_previous"})
        self.assertTrue(self.is_awaiting(report))

    @skipUnlessDBFeature("has_select_for_update")
    def test_rows_are_locked_in_order_before_the_first_event(self):
        report = self.issued_report()
        correction, client = self.propose(report), self.as_user(self.deputy)
        with CaptureQueriesContext(connection) as captured:
            client.post(reverse("reports:correction_approve", args=[correction.pk]))
        self.assertEqual(self.now(correction).status, "approved")
        assert_rows_locked_before_first_event(self, captured)
        locks = [query["sql"] for query in captured.captured_queries if " FOR UPDATE" in query["sql"]]
        tables = [re.search(r'FROM "(\w+)"', sql)[1] for sql in locks]
        self.assertEqual(
            [table for table in tables if not table.startswith(("auditlog_", "django_"))],
            ["engagements_engagement", "reports_periodicreport", TABLE, "correspondence_entry"],
        )


class PrintedTests(CorrectionTestCase):
    def signature(self, html):
        return html[html.index('<div class="sg">' if '<div class="sg">' in html else '<div class="signature-row">'):]

    def test_printed_approver_is_the_correction_approver(self):
        User.objects.filter(pk=self.deputy.pk).update(full_name="معتمد التصحيح")
        for name, report in self.three_templates().items():
            with self.subTest(name):
                number, issuer = report.official_reference, report.approved_issuer
                first = next(html for html in reversed(self.rendered) if number in html)
                self.decide("approve", self.propose(report))
                printed, report = self.rendered[-1], self.now(report)
                signature = text_of(self.signature(printed))
                self.assertIn("معتمد التصحيح", signature)
                self.assertIn("معاون مدير", signature)
                self.assertNotEqual(printed, first)
                self.assertEqual((report.official_reference, report.approved_issuer), (number, issuer))
                self.assertIn(number, printed)
                self.assertTrue(number.startswith("4/1/"))
                self.assertEqual((report.approved_by, report.reviewed_by), (self.director, self.division_head))
                self.assertIn("director" if name == "v2" else "مسؤول الشعبة المشرف", text_of(first))

    def test_preparers_and_period_stay_as_approved(self):
        self.join(self.preparer, 1)
        report = self.submit(self.draft())
        self.post("report_review", report, self.division_head)
        self.post("report_approve", report, self.director)
        self.go("report_issue", report)
        self.leave(self.preparer)
        self.join(self.other_auditor)
        report = self.now(report)
        correction = self.propose(report)
        for key in ("preparers", "period"):
            self.assertEqual(correction.content[key], report.approved_content[key])
        self.assertEqual(correction.content["approver"], {"name": "", "title": ""})
        self.decide("approve", correction)
        self.assertIn("preparer", text_of(self.signature(self.rendered[-1])))
        self.assertNotIn("other_auditor", self.rendered[-1])

    def test_content_is_what_was_previewed(self):
        self.finding("عنوان عند التقديم")
        for name, report in self.three_templates().items():
            with self.subTest(name):
                self.text("introduction", f"مقدمة {name}")
                correction = self.propose(report)
                self.look(correction)
                previewed = self.rendered[-1]
                Finding.objects.update(title_ar="عنوان بعد التقديم")
                self.text("introduction", "نص بعد التقديم")
                self.look(correction)
                self.assertEqual(self.rendered[-1], previewed)
                self.decide("approve", correction)
                issued, version = self.rendered[-1], self.now(correction).version
                body = lambda html: WATERMARK.sub("", html[:html.index(self.signature(html))])  # noqa: E731
                self.assertEqual(body(issued), body(previewed))
                self.assertIn(f"مقدمة {name}", issued)
                self.assertNotIn("بعد التقديم", issued)
                # بصمة النسخة بصمة ما طُبع: لقطة التصحيح ومعتمده
                key = "approver" if name == "v2" else "correction_approver"
                approver = {"name": "deputy", "title": f"معاون مدير {self.department(correction)}"}
                self.assertEqual(version.content_sha256, pdf_service.snapshot_sha256({**correction.content, key: approver}))
                self.assertEqual(self.now(correction).content, correction.content)
                Finding.objects.update(title_ar="عنوان عند التقديم")

    def department(self, correction):
        return correction.content.get("header", {}).get("department") or pdf_service.SystemSettings.load().division_name

    def test_preview_is_watermarked(self):
        for name, report in self.three_templates().items():
            correction = self.propose(report)
            with self.subTest(name):
                self.assertEqual(self.look(correction).status_code, 200)
                self.assertRegex(self.rendered[-1], WATERMARK)
                self.assertIn(report.official_reference, self.rendered[-1])
                self.decide("approve", correction)
                self.assertNotRegex(self.rendered[-1], WATERMARK)

    @with_weasyprint
    def test_watermark_is_on_the_laid_out_page(self):
        for name, report in self.three_templates().items():
            correction = self.propose(report)
            self.look(correction)
            with self.subTest(name):
                self.assertIn("مسودة", lay_out(self.rendered[-1], fixed=True)[0].text)

    def test_printed_and_stored_arabic_whatever_the_interface_language(self):
        """كل خطوة من `/en/` تطابق ما تعطيه العربية: اللقطة المحفوظة والمعاينة والملف الصادر، وتبقى رسالتها بلغة المستخدم."""
        self.finding()
        SystemSettings.objects.all().delete()  # النصوص الافتراضية مترجمة، والمحفوظة لا
        AnnualPlan.objects.bulk_create([AnnualPlan(year=2027, title_ar="خطة", status=PlanStatus.EFFECTIVE)])
        annual = {"report_type": ReportType.ANNUAL_INTERNAL_AUDIT, "engagement": None}
        reports = {
            "v2": self.make_report(), "legacy": self.make_report(ReportState.APPROVED), "annual": self.make_report(**annual),
            "annual without a snapshot": self.make_report(ReportState.APPROVED, **annual),
        }
        AnnualAuditOpinion.objects.bulk_create([
            AnnualAuditOpinion(
                report=report, body="رأي مهني", prepared_by=self.member_auditor, last_edited_by=self.member_auditor,
                approved_by=self.director, approved_at=DECEMBER,
            )
            for name, report in reports.items() if name.startswith("annual")
        ])
        for name, report in reports.items():
            with self.subTest(name):
                (arabic, messages_ar), (english, messages_en) = (self.whole_path(report, lang) for lang in ("ar", "en"))
                for step, printed in arabic.items():
                    self.assertEqual(english[step], printed, step)
                self.assertIn("صدر التقرير", messages_ar)
                self.assertNotIn("صدر التقرير", messages_en)
                for message in ("Report issued.", "Correction approved and issued as a new numbered version."):
                    self.assertIn(message, messages_en)

    def whole_path(self, report, lang):
        """من المعاينة إلى صدور التصحيح بلغة واجهة واحدة، ثم يُلغى كله ليُعاد بالأخرى."""
        found, pages = {}, []

        def act(step, name, pk, user, method="post", **data):
            before = len(self.rendered)
            response = getattr(self.as_user(user), method)(url_in(lang, f"reports:{name}", pk), data, follow=True)
            self.assertEqual(response.status_code, 200)
            if method == "post":
                pages.append(unescape(response.content.decode()))
            if len(self.rendered) > before:
                found[step] = self.rendered[-1]

        with transaction.atomic():
            act("معاينة", "report_pdf", report.pk, self.viewer, "get")
            if report.state == ReportState.UNDER_REVIEW:
                act("اعتماد", "report_approve", report.pk, self.director)
                found["لقطة الاعتماد"] = self.now(report).approved_content
            act("إصدار", "report_issue", report.pk, self.director)
            act("معاينة الصادر", "report_pdf", report.pk, self.viewer, "get")
            act("تقديم", "report_correct", report.pk, self.director, reason=REASON)
            correction = report.corrections.get()
            found["لقطة التصحيح"] = correction.content
            act("معاينة التصحيح", "correction_preview", correction.pk, self.deputy, "get")
            act("إصدار التصحيح", "correction_approve", correction.pk, self.deputy)
            self.assertEqual(self.now(correction).status, "approved")
            transaction.set_rollback(True)
        self.assertLessEqual({"معاينة", "إصدار", "لقطة التصحيح", "معاينة التصحيح", "إصدار التصحيح"}, set(found))
        return found, "\n".join(pages)

    def test_annual_correction(self):
        report = self.annual_issued()
        opinion = AnnualAuditOpinion.objects.values().get()
        correction = self.propose(report)
        self.assertEqual(correction.content["annual_opinion"]["body"], "رأي مهني")
        self.decide("approve", correction)
        self.assertEqual(AnnualAuditOpinion.objects.values().get(), opinion)
        self.assertIn("رأي مهني", self.rendered[-1])
        self.assertEqual(self.now(report).state, ReportState.CORRECTED)

    def test_corrections_before_the_upgrade_stay_without_a_request(self):
        report = self.old_issued()
        self.version(report, 2)
        PeriodicReport.objects.filter(pk=report.pk).update(state=ReportState.CORRECTED)
        self.assertEqual(self.page(report).status_code, 200)
        correction = self.propose(report)
        self.assertEqual(correction.base_version_no, 2)
        self.decide("approve", correction)
        self.assertEqual((self.now(correction).version.version_no, report.corrections.count()), (3, 1))


class PreviewTests(CorrectionTestCase):
    def test_preview_recorded_or_refused(self):
        report = self.issued_report()
        correction = self.propose(report)
        response = self.look(correction)
        self.assertEqual((response.status_code, response["Content-Type"]), (200, "application/pdf"))
        self.assertIn("no-store", response["Cache-Control"])
        event = self.events("report_pdf_viewed").latest("created_at")
        self.assertEqual((event.object_id, event.actor), (str(report.pk), self.deputy))
        self.assertEqual(
            (event.detail["source"], event.detail["correction_id"], event.detail["content_sha256"]),
            ("correction_preview", str(correction.pk), correction.content_sha256),
        )
        with mock.patch("apps.reports.views.record", side_effect=Boom), self.assertRaises(Boom):
            self.look(correction)

    def test_preview_is_for_those_who_submit_or_decide_and_see_the_report(self):
        correction = self.propose(self.issued_report())
        for user, status in (
            (self.director, 200), (self.deputy, 200), (self.division_head, 403), (self.member_auditor, 403), (self.viewer, 403),
            (self.auditee, 403),
        ):
            with self.subTest(user.username):
                self.assertEqual(self.look(correction, user).status_code, status)
        with self.subTest("إصدار بلا اطلاع"):
            admin = make_user("sysadmin_user", "sysadmin")
            enable_mfa(admin)
            UserPermission.objects.create(user=admin, permission=Permission.objects.get(code="report.issue"))
            self.assertEqual(self.look(correction, admin).status_code, 403)


class PageTests(CorrectionTestCase):
    def accepted(self, user, event, call):
        """هل نفّذ الخادم الطلب؟ ثم يُرجَع كل أثر له."""
        with transaction.atomic():
            before = AuditEvent.objects.filter(event_code=event).count()
            call(self.as_user(user))
            done = AuditEvent.objects.filter(event_code=event).count() > before
            transaction.set_rollback(True)
        return done

    def test_page_offers_exactly_what_the_server_accepts(self):
        untitled, former = make_user("untitled", "head", head_title=""), make_user("former", "head", head_title="deputy")
        for user in (untitled, former):
            enable_mfa(user)
        reports = {"المدير قدّمه": self.issued_report(), "المعاون قدّمه": self.issued_report(), "بلا صفة قدّمه": self.old_issued()}
        for report in reports.values():
            ReportPreparer.objects.create(report=report, user=former)
        pending = {
            name: self.propose(report, actor)
            for (name, report), actor in zip(reports.items(), (self.director, self.deputy, untitled))
        }
        offered = set()
        for name, correction in pending.items():
            for user in (self.director, self.deputy, untitled, former, self.division_head, self.member_auditor, self.viewer):
                for lang in ("ar", "en"):
                    page = self.as_user(user).get(url_in(lang, "reports:report_detail", correction.report_id)).content.decode()
                    for action, event in (
                        ("approve", "report_corrected"), ("reject", "report_correction_rejected"),
                        ("withdraw", "report_correction_withdrawn"), ("preview", "report_pdf_viewed"),
                    ):
                        with self.subTest(state=name, user=user.username, action=action, lang=lang):
                            url = url_in(lang, f"reports:correction_{action}", correction.pk)
                            call = (lambda c: c.get(url)) if action == "preview" else (lambda c: c.post(url, {"reason": REFUSAL}))
                            accepted = self.accepted(user, event, call)
                            self.assertEqual(f'"{url}"' in page, accepted)
                            if accepted:
                                offered.add((name, user.username, action))
        decide, both = {"approve", "reject", "preview"}, {"withdraw", "preview"}
        self.assertEqual(offered, {
            *(("المدير قدّمه", "director", action) for action in both), *(("المدير قدّمه", "deputy", action) for action in decide),
            *(("المعاون قدّمه", "deputy", action) for action in both), *(("المعاون قدّمه", "director", action) for action in decide),
            *(("بلا صفة قدّمه", "untitled", action) for action in both),
            *(("بلا صفة قدّمه", name, action) for name in ("director", "deputy") for action in decide),
            *((name, user, "preview") for name in pending for user in ("director", "deputy", "untitled", "former")),
        })

    def test_page_shows_the_pending_one_and_past_decisions(self):
        report = self.issued_report()
        self.decide("reject", self.propose(report, reason="الأول"), reason=REFUSAL)
        self.decide("withdraw", self.propose(report, reason="الثاني"), self.director)
        self.decide("approve", self.propose(report, reason="الثالث"))
        self.propose(report, reason="الرابع")
        for user in (self.director, self.viewer):
            text = text_of(self.page(report, user).content.decode())
            for shown in ("الأول", REFUSAL, "الثاني", "الثالث", "الرابع", "مرفوض", "مسحوب", "معتمد", "ينتظر الاعتماد"):
                self.assertIn(shown, text)
        english = text_of(self.page(report, prefix="/en").content.decode())
        for shown in ("Rejected", "Withdrawn", "Awaiting approval"):
            self.assertIn(shown, english)

    def test_reason_is_escaped(self):
        report = self.issued_report()
        self.propose(report, reason="<script>x</script>")
        self.assertNotContains(self.page(report), "<script>x</script>")


class TraceTests(CorrectionTestCase):
    def test_reason_and_people_in_audit(self):
        report = self.issued_report()
        rejected = self.propose(report)
        event = self.events("report_correction_submitted").get()
        self.assertEqual((event.object_id, event.actor), (str(report.pk), self.director))
        self.assertEqual(event.detail["reason"], REASON)
        self.assertEqual((event.detail["correction_id"], event.detail["content_sha256"]), (str(rejected.pk), rejected.content_sha256))
        self.decide("reject", rejected, reason=REFUSAL)
        event = self.events("report_correction_rejected").get()
        self.assertEqual((event.actor, event.detail["reason"], event.detail["submitted_by"]), (self.deputy, REFUSAL, "director"))
        self.decide("withdraw", self.propose(report), self.director)
        self.assertEqual(self.events("report_correction_withdrawn").get().actor, self.director)
        approved = self.propose(report)
        self.decide("approve", approved)
        event, version = self.events("report_corrected").get(), self.version_of(report, 2)
        self.assertEqual(
            {key: event.detail[key] for key in ("version_no", "sha256", "content_sha256", "reason", "submitted_by", "approved_by", "correction_id")},
            {"version_no": 2, "sha256": version.sha256, "content_sha256": version.content_sha256, "reason": REASON,
             "submitted_by": "director", "approved_by": "deputy", "correction_id": str(approved.pk)},
        )

    def recipients(self, event):
        return sorted(Notification.objects.filter(event_code=event).values_list("recipient__username", flat=True))

    def test_notifications_reach_who_may_approve_then_the_submitter(self):
        for name, extra in (("former", {}), ("untitled", {"head_title": ""}), ("gone", {"is_active": False})):
            make_user(name, "head", **{"head_title": "deputy", **extra})
        report = self.issued_report()
        ReportPreparer.objects.create(report=report, user=User.objects.get(username="former"))
        correction = self.propose(report)
        self.assertEqual(self.recipients(Event.REPORT_CORRECTION_SUBMITTED), ["deputy"])
        self.decide("reject", correction, reason=REFUSAL)
        self.assertEqual(self.recipients(Event.REPORT_CORRECTION_DECIDED), ["director"])
        self.decide("withdraw", self.propose(report), self.director)
        self.assertEqual(self.recipients(Event.REPORT_CORRECTION_DECIDED), ["director"])  # السحب فعل مقدّمه
        self.decide("approve", self.propose(report))
        self.assertEqual(self.recipients(Event.REPORT_CORRECTION_DECIDED), ["director", "director"])
        page = self.as_user(self.director).get(reverse("notifications:list")).content.decode()
        self.assertNotIn(REASON, page)
        self.assertNotIn(REFUSAL, page)

    def test_who_no_longer_sees_the_report_is_not_notified(self):
        correction = self.propose(self.issued_report())
        User.objects.filter(pk=self.director.pk).update(role=self.auditee.role, head_title="", entity=self.auditee.entity)
        self.decide("reject", correction, reason=REFUSAL)
        self.assertEqual(self.recipients(Event.REPORT_CORRECTION_DECIDED), [])


class DistributionTests(CorrectionTestCase):
    def test_latest_version_is_read_on_the_locked_report(self):
        report = self.issued_report()
        real, corrected = report_views.actions.locked_report, []

        def after_the_correction(pk):
            """يصدر التصحيح بين فتح الطلب وقفله."""
            if not corrected:
                corrected.append(None)
                correction = corrections.submit(pk, REASON, actor=self.director, ip=IP)
                corrected[0] = corrections.approve(correction.pk, actor=self.deputy, ip=IP)
            return real(pk)

        with mock.patch.object(report_views.actions, "locked_report", side_effect=after_the_correction):
            self.go("report_distribute", report, recipient_entity="compliance", channel="تسليم مباشر", distributed_on="2026/12/20")
        self.assertEqual(ReportDistribution.objects.get().version, corrected[0])


class ModelTests(CorrectionTestCase):
    """النموذج يرفض ما يرفضه المحفِّز، على القاعدتين."""

    def refused(self, correction, **values):
        row = self.now(correction)
        for name, value in values.items():
            setattr(row, name, value)
        with self.assertRaises(ValidationError):
            row.save()

    def test_starts_pending_and_undecided(self):
        report = self.issued_report()
        fields = {"report": report, "reason": REASON, "submitted_by": self.director, "content": {}, "content_sha256": "0", "base_version_no": 1}
        for bad in (
            {"status": "approved"}, {"status": "withdrawn"}, {"decided_by": self.deputy}, {"decided_at": DECEMBER},
            {"rejection_reason": "س"}, {"version": self.version_of(report, 1)}, {"base_version_no": 0},
        ):
            with self.subTest(bad), self.assertRaises(ValidationError):
                ReportCorrection(**{**fields, **bad}).save()

    def test_decided_once_by_the_right_person_and_version(self):
        report = self.issued_report()
        correction = self.propose(report)
        by_deputy, by_director = {"decided_by": self.deputy, "decided_at": DECEMBER}, {"decided_by": self.director, "decided_at": DECEMBER}
        first = self.version_of(report, 1)
        for bad in (
            {}, {"reason": "آخر"}, {"content": {}}, {"base_version_no": 0}, {"submitted_by": self.deputy},
            {"status": "approved", **by_deputy}, {"status": "approved", **by_deputy, "version": first},
            {"status": "rejected", **by_director, "rejection_reason": "س"}, {"status": "rejected", **by_deputy},
            {"status": "rejected", **by_deputy, "rejection_reason": " "}, {"status": "withdrawn", **by_deputy},
            {"status": "withdrawn", **by_director, "rejection_reason": "س"}, {"status": "withdrawn", **by_director, "version": first},
        ):
            with self.subTest(bad):
                self.refused(correction, **bad)
        self.decide("reject", correction, reason=REFUSAL)
        for bad in ({"status": "pending", "decided_by": None, "decided_at": None, "rejection_reason": ""}, {"rejection_reason": "آخر"}):
            with self.subTest(after="الرفض", bad=bad):
                self.refused(correction, **bad)

    def test_approved_only_by_the_version_it_issued(self):
        report, other = self.issued_report(), self.issued_report()
        correction = self.propose(report)

        def version(number, on=report, watermarked=False, reason=REASON):
            return self.version(on, number, watermarked, reason)

        for label, make in (
            ("تقرير آخر", lambda: (version(2), version(2, on=other))[1]), ("سبب آخر", lambda: version(2, reason="آخر")),
            ("علامة مائية", lambda: version(2, watermarked=True)), ("ليست الأحدث", lambda: (version(2), version(3))[0]),
        ):
            with self.subTest(label), transaction.atomic():
                self.refused(correction, status="approved", decided_by=self.deputy, decided_at=DECEMBER, version=make())
                transaction.set_rollback(True)

    def test_kept_and_not_updated_in_bulk(self):
        correction = self.propose(self.issued_report())
        for action in (
            correction.delete, ReportCorrection.objects.all().delete, lambda: ReportCorrection.objects.update(reason="آخر"),
        ):
            with self.assertRaises(ValidationError):
                action()

    def test_constraints_hold_without_the_model(self):
        """`bulk_create` وتحديث بلا مدير النموذج: قيود القاعدتين وحدها."""
        correction = self.propose(self.issued_report())
        by = {"decided_by": self.deputy, "decided_at": DECEMBER}
        for bad in (
            {"reason": ""}, {"decided_by": self.deputy}, {"status": "approved", **by}, {"status": "rejected", **by},
            {"status": "rejected", **by, "decided_by": self.director, "rejection_reason": "س"}, {"status": "withdrawn", **by},
            {"status": "withdrawn", "decided_at": DECEMBER},
        ):
            with self.subTest(bad), self.assertRaises(IntegrityError), transaction.atomic():
                self.tamper_correction(correction, **bad)


@on_postgres
class SqlCorrectionTests(CorrectionTestCase, SqlTestCase):
    def setUp(self):
        super().setUp()
        self.report = self.issued_report()
        self.correction = self.propose(self.report)
        self.by_deputy = {"decided_by_id": self.deputy.pk, "decided_at": DECEMBER}
        self.by_director = {"decided_by_id": self.director.pk, "decided_at": DECEMBER}

    def new_version(self, number, report=None, reason=REASON, watermarked=False):
        return self.version(report or self.report, number, watermarked, reason)

    def insert(self, **changes):
        values = {
            "id": self.director.pk, "report_id": self.report.pk, "reason": REASON, "submitted_by_id": self.director.pk, "submitted_at": DECEMBER,
            "content": "{}", "content_sha256": "0", "base_version_no": 1, "status": "pending", "decided_by_id": None, "decided_at": None,
            "rejection_reason": "", "version_id": None, **changes,
        }
        return self.sql(f"INSERT INTO {TABLE} ({', '.join(values)}) VALUES ({', '.join(['%s'] * len(values))})", *values.values())

    def test_inserted_pending_and_undecided_only(self):
        self.decide("reject", self.correction, reason=REFUSAL)
        first = self.version_of(self.report, 1)
        for bad in (
            {"status": "approved", **self.by_deputy, "version_id": first.pk}, {"status": "rejected", **self.by_deputy, "rejection_reason": "س"},
            {"status": "withdrawn", **self.by_director}, {"decided_by_id": self.deputy.pk}, {"decided_at": DECEMBER},
            {"rejection_reason": "س"}, {"version_id": first.pk},
        ):
            with self.subTest(bad):
                self.assertBlocked("starts pending", self.insert, **bad)
        self.assertBlocked("latest version", self.insert, base_version_no=0)
        self.assertEqual(self.insert(), 1)
        self.assertBlocked("uniq_pending", self.insert, id=self.deputy.pk)

    def test_what_was_submitted_never_changes(self):
        other = self.issued_report()
        for column, value in (
            ("id", self.director.pk), ("report_id", other.pk), ("reason", "آخر"), ("submitted_by_id", self.deputy.pk),
            ("submitted_at", JANUARY), ("content", "{}"), ("content_sha256", "0"), ("base_version_no", 0),
        ):
            with self.subTest(column):
                self.assertBlocked("never changes", self.write, self.correction, **{column: value})
                self.assertBlocked(
                    "never changes", self.write, self.correction, status="withdrawn", **{**self.by_director, column: value}
                )
        self.assertBlocked("only by its decision", self.write, self.correction, status="pending")
        self.assertBlocked("only by its decision", self.write, self.correction, status="rejected", rejection_reason="س")

    def test_people_and_reasons_of_a_decision(self):
        version = self.new_version(2)
        for bad in (
            {"status": "approved", **self.by_director, "version_id": version.pk},
            {"status": "rejected", **self.by_director, "rejection_reason": "س"}, {"status": "withdrawn", **self.by_deputy},
        ):
            with self.subTest(bad):
                self.assertBlocked("only the submitter withdraws", self.write, self.correction, **bad)
        for bad in (
            {"status": "rejected", **self.by_deputy}, {"status": "rejected", **self.by_deputy, "rejection_reason": "  "},
            {"status": "withdrawn", **self.by_director, "rejection_reason": "س"},
            {"status": "approved", **self.by_deputy, "version_id": version.pk, "rejection_reason": "س"},
        ):
            with self.subTest(bad):
                self.assertBlocked("rejection reason", self.write, self.correction, **bad)
        for bad in (
            {"status": "rejected", **self.by_deputy, "rejection_reason": "س"}, {"status": "withdrawn", **self.by_director},
        ):
            with self.subTest(bad):
                self.assertBlocked("only an approved correction", self.write, self.correction, **bad, version_id=version.pk)

    def approve_with(self, version):
        return self.write(self.correction, status="approved", version_id=version and version.pk, **self.by_deputy)

    def test_approval_needs_the_version_it_issued(self):
        blocked = lambda version: self.assertBlocked("needs the version", self.approve_with, version)  # noqa: E731
        blocked(None)
        with self.subTest("نسخة سابقة لها السبب نفسه"), transaction.atomic():
            self.approve_with(self.new_version(2))
            again = self.propose(self.report)  # بسبب التصحيح السابق نفسه
            self.assertBlocked(
                "needs the version", self.write, again, status="approved", version_id=self.version_of(self.report, 2).pk, **self.by_deputy
            )
            transaction.set_rollback(True)
        for label, make in (
            ("علامة مائية", lambda: self.new_version(2, watermarked=True)), ("سبب آخر", lambda: self.new_version(2, reason="آخر")),
            ("تقرير آخر", lambda: (self.new_version(2), self.new_version(2, report=self.issued_report()))[1]),
            ("ليست الأحدث", lambda: (self.new_version(2), self.new_version(3))[0]),
        ):
            with self.subTest(label), transaction.atomic():
                blocked(make())
                transaction.set_rollback(True)
        self.approve_with(self.new_version(2))

    def test_decided_never_changes_and_no_row_is_deleted(self):
        self.assertBlocked("DELETE blocked", self.sql, f"DELETE FROM {TABLE}")
        self.decide("approve", self.correction)
        for ending, actor in (("reject", self.deputy), ("withdraw", self.director), (None, None)):
            for row in models.QuerySet(ReportCorrection).exclude(status="pending"):
                for values in ({"status": "pending"}, {"decided_at": JANUARY}, {"decided_by_id": self.auditee.pk}, {"rejection_reason": "آخر"}, {"version_id": None}):
                    with self.subTest(status=row.status, values=values):
                        self.assertBlocked("decided correction never", self.write, row, **values)
            if ending:
                self.decide(ending, self.propose(self.report), actor, reason=REFUSAL)
        self.assertBlocked("DELETE blocked", self.sql, f"DELETE FROM {TABLE}")


@on_postgres
class ConcurrentTests(SerializedReportTestCase):
    """كل سباق بترتيبيه: الأول يقف عند حدثه حتى ينتظر الثاني قفله."""

    def setUp(self):
        super().setUp()
        open_register()
        self.deputy = make_user("deputy", "head", head_title="deputy")
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        for patcher in (
            override_settings(MEDIA_ROOT=media.name),
            mock.patch("apps.reports.pdf.html_to_pdf", side_effect=lambda html: b"%PDF" + html.encode()),
        ):
            patcher.__enter__()
            self.addCleanup(patcher.__exit__, None, None, None)
        self.count = 0

    def pending(self):
        self.count += 1
        report = self.make_report(self.count)
        self.submitting(report)()
        self.call(report_views.report_review, self.supervisor, report.pk)
        self.call(report_views.report_approve, self.director, report.pk)
        self.call(report_views.report_issue, self.director, report.pk)
        return report, corrections.submit(report.pk, REASON, actor=self.director, ip=IP)

    def approving(self, correction, actor=None):
        return lambda: corrections.approve(correction.pk, actor=actor or self.deputy, ip=IP)

    def outcome(self, report, correction):
        correction.refresh_from_db()
        return correction.status, sorted(report.versions.values_list("version_no", flat=True))

    def test_two_approvals_issue_one_version(self):
        report, correction = self.pending()
        second = make_user("second", "head", head_title="deputy")
        self.one_after_the_other(corrections, self.approving(correction), self.approving(correction, second), "refused")
        self.assertEqual(self.outcome(report, correction), ("approved", [1, 2]))
        self.assertEqual(correction.decided_by, self.deputy)
        self.assertEqual(AuditEvent.objects.filter(event_code="report_corrected").count(), 1)

    def test_approval_with_withdrawal(self):
        withdrawing = lambda correction: lambda: corrections.withdraw(correction.pk, actor=self.director, ip=IP)  # noqa: E731
        for first, second, expected in (
            (self.approving, withdrawing, ("approved", [1, 2])), (withdrawing, self.approving, ("withdrawn", [1])),
        ):
            report, correction = self.pending()
            with self.subTest(expected):
                self.one_after_the_other(corrections, first(correction), second(correction), "refused")
                self.assertEqual(self.outcome(report, correction), expected)

    def test_approval_with_distribution(self):
        """التوزيع بعد الاعتماد يأخذ نسخته، وقبله يأخذ الأصل."""
        data = {"recipient_entity": "compliance", "channel": "تسليم", "distributed_on": "2026/12/20"}
        for module, order, expected in ((corrections, ("approve", "distribute"), 2), (report_views, ("distribute", "approve"), 1)):
            report, correction = self.pending()
            steps = {
                "approve": self.approving(correction),
                "distribute": lambda: self.call(report_views.report_distribute, self.director, report.pk, **data),
            }
            with self.subTest(order):
                self.one_after_the_other(module, *(steps[name] for name in order))
                self.assertEqual(ReportDistribution.objects.get(version__report=report).version.version_no, expected)
                self.assertEqual(self.outcome(report, correction), ("approved", [1, 2]))

    def test_two_submissions_leave_one_pending(self):
        report, correction = self.pending()
        corrections.withdraw(correction.pk, actor=self.director, ip=IP)
        submitting = lambda actor: lambda: corrections.submit(report.pk, REASON, actor=actor, ip=IP)  # noqa: E731
        self.one_after_the_other(corrections, submitting(self.director), submitting(self.deputy), "refused")
        self.assertEqual(report.corrections.filter(status="pending").get().submitted_by, self.director)


class MigrationTests(SimpleTestCase):
    def test_trigger_freezes_exactly_what_the_model_freezes(self):
        self.assertEqual(migration.SUBMITTED, ("id", *ReportCorrection.SUBMITTED_FIELDS))
        decision = {"status", "decided_by_id", "decided_at", "rejection_reason", "version_id"}
        self.assertEqual({field.attname for field in ReportCorrection._meta.concrete_fields}, {*migration.SUBMITTED, *decision})

    def test_trigger_runs_on_postgresql_only(self):
        editor = SimpleNamespace(connection=SimpleNamespace(vendor="sqlite"), execute=self.fail)
        for step in (migration.create_trigger, migration.drop_trigger, migration.restrict_app_role):
            step(None, editor)


class ReverseTests(TransactionTestCase):
    """التراجع يُرفض قبل أي تغيير متى وُجد طلب أو تنبيه من المرحلة، ويعود ويرجع قبل الاستعمال."""

    TARGETS = (("reports", "0014_report_template_family"), ("notifications", "0010_correspondence_deadline_events"))

    def setUp(self):
        self.addCleanup(self.latest)

    def latest(self):
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    def applied(self):
        return set(MigrationRecorder(connection).applied_migrations())

    def assertRefused(self, row):
        before, rows = self.applied(), type(row).objects.count()
        for target in self.TARGETS:
            with self.subTest(target), self.assertRaisesRegex(RuntimeError, "reports/0015"):
                MigrationExecutor(connection).migrate([target])
            self.assertEqual((self.applied(), type(row).objects.count()), (before, rows))

    def test_goes_back_and_forth_before_use(self):
        before = self.applied()
        events = {("notifications", "0011_report_correction_events")}
        for target, gone in zip(self.TARGETS, (events | {("reports", "0015_report_corrections")}, events)):
            with self.subTest(target):
                MigrationExecutor(connection).migrate([target])
                self.assertEqual(before - self.applied(), gone)
                self.latest()
                self.assertEqual(self.applied(), before)

    def test_refused_after_a_correction(self):
        head = make_user("head", "head")
        report = PeriodicReport.objects.create(report_type="quarterly", period_year=2026, report_number=1, created_by=head)
        self.assertRefused(ReportCorrection.objects.create(
            report=report, reason=REASON, submitted_by=head, content={}, content_sha256="0", base_version_no=0
        ))

    def test_refused_after_a_notification(self):
        self.assertRefused(Notification.objects.create(recipient=make_user("head", "head"), event_code="report_correction_decided"))
