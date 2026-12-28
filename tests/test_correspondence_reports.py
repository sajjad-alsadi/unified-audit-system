"""رقم التقرير من سجل الصادر عند الإصدار، وقيده بعد التصحيح (docs/specs/correspondence.md §4.1 و§12.1 و§12.3، والمعايير 8 و12 و17).

الساعة ثابتة في كل اختبار: لا يعتمد شيء هنا على تاريخ التشغيل.
"""
import re
import shutil
import tempfile
import uuid
from datetime import date
from html import unescape
from pathlib import Path
from unittest import mock, skipUnless

from django.conf import settings
from django.contrib.messages.storage.cookie import CookieStorage
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import RequestFactory, SimpleTestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation

from apps.accounts.models import AccessRequest, Division, User
from apps.auditlog import service as auditlog
from apps.correspondence import entries, outgoing
from apps.correspondence.models import (
    Circulation,
    Classification,
    Direction,
    Entry,
    EntryFile,
    Issuer,
    Kind,
    RegisterCounter,
    Status,
)
from apps.notifications.models import Event, Notification
from apps.notifications.service import reference_for
from apps.reports import corrections
from apps.reports import pdf as pdf_service
from apps.reports import views as report_views
from apps.reports.models import LEGACY_TEMPLATE, PeriodicReport, ReportCorrection, ReportState, ReportType, ReportVersion
from tests.base import REPORT_DETAILS, assert_rows_locked_before_first_event, enable_mfa, make_role, make_user, open_register, race, seed_letter_templates
from tests.test_correspondence_archive import DECEMBER, JANUARY, LAST_MINUTE, MIDNIGHT, ArchivePageTestCase
from tests.test_correspondence_files import TEST_CARD, pdf_bytes
from tests.test_correspondence_outgoing import IP, letter_data, other_pdf, seen_now

UNSET_TITLE = "غير محددة (مدير القسم أو معاونه)"
FORMER_HEAD = {
    "ar": "معتمد هذا التقرير deputy لم يعد بدور مدير القسم ومعاونه، فلا تُضبط له صفة ولا يُعرف رمز مُصدِره. "
    "اطلب من مدير التطبيق إعادة الدور إليه مؤقتاً بطلب صلاحية ثم ضبط صفته، وأصدر التقرير بعدها.",
    "en": "The approver of this report, deputy, no longer has the Head and Deputy Head of Department role, so their title cannot be "
    "set and the issuer code is unknown. Ask the application administrator to restore the role temporarily through an access request "
    "and set the title, then issue the report.",
}
NOT_OPEN = "رقم افتتاح سجل الصادر"


class Boom(Exception):
    pass


def text_of(markup):
    """النص بلا وسوم وبمسافة واحدة، كما يقرؤه المستخدم."""
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", markup)))


def fake_pdf(rendered):
    def convert(html):
        rendered.append(html)
        return pdf_bytes() + b"\n%" + uuid.uuid4().hex.encode()

    return convert


class ReportTestCase(ArchivePageTestCase):
    """تقرير لمهمة الشعبة أعدّه أحد فريقها؛ والسجل مفتوح عند 39."""

    def setUp(self):
        super().setUp()
        self.rendered = []
        patcher = mock.patch("apps.reports.pdf.html_to_pdf", side_effect=fake_pdf(self.rendered))
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_report(self, state=ReportState.UNDER_REVIEW, **fields):
        """ما طُلب معتمداً أو صادراً مباشرة يمثل ما اعتُمد قبل الترقية، فقالبه القديم؛ ويُدرج به لأن الحفظ والمحفِّز يرفضان كتابته بعدها."""
        report = PeriodicReport(
            **{
                "report_type": ReportType.ENGAGEMENT_RESULTS,
                "engagement": self.engagement,
                "period_year": 2026,
                "report_number": next(self.numbers),
                "created_by": self.member_auditor,
                **REPORT_DETAILS,
                **fields,
            }
        )
        if report.report_type == ReportType.ENGAGEMENT_RESULTS and state not in (ReportState.DRAFT, ReportState.UNDER_REVIEW):
            report.template_family = LEGACY_TEMPLATE
        PeriodicReport.objects.bulk_create([report])
        if state != ReportState.DRAFT:
            changes = {"state": state, "reviewed_by": self.division_head}
            if state != ReportState.UNDER_REVIEW:
                changes["approved_by"] = fields.get("approved_by", self.director)
            PeriodicReport.objects.filter(pk=report.pk).update(**changes)
        return self.now(report)

    def now(self, row):
        return type(row).objects.get(pk=row.pk)

    def go(self, name, report, actor=None, **data):
        return self.as_user(actor or self.director).post(reverse(f"reports:{name}", args=[report.pk]), data, follow=True)

    def page(self, report, actor=None, prefix=""):
        return self.as_user(actor or self.director).get(prefix + reverse("reports:report_detail", args=[report.pk]))

    def approved_report(self, actor=None, **fields):
        report = self.make_report(**fields)
        self.go("report_approve", report, actor)
        report = self.now(report)
        self.assertEqual(report.state, ReportState.APPROVED)
        return report

    def issued_report(self, actor=None, **fields):
        report = self.approved_report(actor, **fields)
        self.go("report_issue", report)
        report = self.now(report)
        self.assertEqual(report.state, ReportState.ISSUED)
        return report

    def corrected(self, report, reason="تصويب جدول", approver=None):
        """يقدّمه المدير ويعتمده غيره، فيصدر (docs/specs/reporting.md §2.8)."""
        self.go("report_correct", report, reason=reason)
        correction = ReportCorrection.objects.get(report=report, status="pending")
        self.as_user(approver or self.deputy).post(reverse("reports:correction_approve", args=[correction.pk]))
        report = self.now(report)
        self.assertEqual(report.state, ReportState.CORRECTED)
        return report

    def entry_of(self, report):
        return Entry.objects.get(report=report)

    def version_of(self, report, number):
        return report.versions.get(version_no=number)

    def sign_version(self, report, number):
        return self.sign(self.entry_of(report), self.director, report_version_id=self.version_of(report, number).pk)

    def is_awaiting(self, report):
        return entries.awaiting_signed_copy(self.entry_of(report))

    def set_title(self, user, title):
        User.objects.filter(pk=user.pk).update(head_title=title)

    def assertNotIssued(self, report, state=ReportState.APPROVED):
        """لا رقم ولا قيد ولا نسخة ولا ملف ولا حدث إصدار."""
        report = self.now(report)
        self.assertEqual(
            (report.state, report.issued_at, report.official_reference, report.official_dated_on), (state, None, "", None)
        )
        self.assertEqual((Entry.objects.filter(kind=Kind.REPORT).count(), report.versions.count(), self.last_number()), (0, 0, 39))
        self.assertEqual(self.stored(), set())
        self.assertFalse(self.events("report_issued").exists() or self.events("entry_report_issued").exists())


class IssueTests(ReportTestCase):
    def test_issue_takes_next_outgoing_number(self):
        report = self.approved_report()
        issued_at = MIDNIGHT.replace(day=23, month=12)
        self.at(issued_at)  # يوم غير يوم الاعتماد
        response = self.go("report_issue", report)
        self.assertContains(response, "4/1/40")
        report, entry = self.now(report), self.entry_of(report)
        self.assertEqual((report.official_reference, report.official_dated_on), ("4/1/40", date(2026, 12, 24)))
        self.assertEqual(
            (entry.direction, entry.kind, entry.status, entry.year, entry.number, entry.dated_on),
            (Direction.OUTGOING, Kind.REPORT, Status.APPROVED, 2026, 40, date(2026, 12, 24)),
        )
        self.assertEqual((entry.engagement, entry.report, entry.addressee), (self.engagement, report, "السيد المدير المفوض"))
        self.assertEqual((entry.created_by, entry.reviewed_by), (self.member_auditor, self.division_head))
        self.assertEqual((entry.approved_by, entry.signatory, report.issued_at), (self.director, self.director, issued_at))
        self.assertEqual((entry.signatory_name, entry.signatory_title), ("director", "مدير القسم"))
        self.assertEqual((entry.classification, entry.circulation_scope), (Classification.SECRET, Circulation.LIMITED))
        self.assertIn(self.engagement.title_ar, entry.subject)
        self.assertEqual((self.last_number(), EntryFile.objects.count()), (40, 0))  # الملف الرسمي لا يُنسخ
        self.assertTrue(self.is_awaiting(report))
        self.assertIn('<bdi dir="ltr">4/1/40</bdi>', self.rendered[-1])
        self.assertNotIn("رقم داخلي", self.rendered[-1])

    def test_legacy_print_carries_the_official_number_and_date(self):
        report = self.make_report(ReportState.APPROVED)
        self.at(MIDNIGHT.replace(day=23, month=12))
        self.go("report_issue", report)
        self.assertEqual(self.now(report).official_dated_on, date(2026, 12, 24))
        self.assertIn("رقم التقرير: 4/1/40", text_of(self.rendered[-1]))
        self.assertIn("2026/12/24", text_of(self.rendered[-1]))

    def test_register_keeps_the_real_approval_time_when_issue_is_later(self):
        report = self.approved_report(self.deputy)
        self.assertEqual(report.approved_at, DECEMBER)
        User.objects.filter(pk=self.deputy.pk).update(is_active=False)
        issued_at = MIDNIGHT.replace(day=23, month=12)
        self.at(issued_at)
        self.go("report_issue", report)
        report, entry = self.now(report), self.entry_of(report)
        self.assertEqual((report.approved_at, entry.approved_at), (DECEMBER, DECEMBER))
        self.assertEqual((report.issued_at, entry.dated_on), (issued_at, date(2026, 12, 24)))
        page = text_of(self.get(self.director, "entry_detail", entry.pk).content.decode())
        self.assertIn(f"اعتمدهdeputy · {timezone.localtime(DECEMBER):%Y/%m/%d %H:%M}", page)

    def test_approval_before_upgrade_shows_the_name_without_a_time(self):
        report = self.make_report(ReportState.APPROVED)
        self.go("report_issue", report)
        report, entry = self.now(report), self.entry_of(report)
        self.assertEqual((report.approved_at, entry.approved_at, entry.approved_by), (None, None, self.director))
        page = text_of(self.get(self.director, "entry_detail", entry.pk).content.decode())
        self.assertRegex(page, r"اعتمدهdirector(?! ·)")

    def test_events_name_the_number(self):
        report = self.issued_report()
        entry = self.entry_of(report)
        event = self.events("entry_report_issued").get()
        self.assertEqual((event.object_id, event.actor, event.detail["entry_reference"]), (str(entry.pk), self.director, "4/1/40"))
        self.assertEqual(event.detail["report_id"], str(report.pk))
        self.assertEqual(self.events("report_issued").get().detail["official_reference"], "4/1/40")
        self.assertEqual(self.events("report_approved").get().detail["issuer"], Issuer.DIRECTOR)

    def test_deputy_approval_gives_4_2(self):
        report = self.issued_report(self.deputy)
        self.assertEqual((report.approved_issuer, report.official_reference), (Issuer.DEPUTY, "4/2/40"))
        self.assertEqual(self.entry_of(report).signatory_title, "معاون المدير")

    def test_unset_title_blocks_report_approval(self):
        report = self.make_report()
        self.set_title(self.director, "")
        self.assertContains(self.go("report_approve", report), UNSET_TITLE)
        report = self.now(report)
        self.assertEqual((report.state, report.approved_by, report.approved_issuer), (ReportState.UNDER_REVIEW, None, None))
        self.assertIsNone(report.approved_content)
        self.assertFalse(self.events("report_approved").exists())

    def test_title_change_or_deactivation_between_approval_and_issue_keeps_issuer(self):
        cases = {
            "تغيّرت": lambda: self.set_title(self.deputy, "director"),
            "مُسحت": lambda: self.set_title(self.deputy, ""),
            "عُطّل": lambda: User.objects.filter(pk=self.deputy.pk).update(is_active=False),
        }
        for number, (label, change) in enumerate(cases.items(), 40):
            with self.subTest(label):
                self.set_title(self.deputy, "deputy")
                report = self.approved_report(self.deputy)
                change()
                self.go("report_issue", report)
                self.assertEqual(self.now(report).official_reference, f"4/2/{number}")
                self.assertEqual(self.entry_of(report).signatory_title, "معاون المدير")

    def test_report_approved_before_upgrade_uses_current_title_or_is_refused(self):
        report = self.make_report(ReportState.APPROVED, approved_by=self.deputy)
        self.set_title(self.deputy, "")
        response = self.go("report_issue", report)
        self.assertContains(response, UNSET_TITLE)
        self.assertNotIssued(report)
        self.assertIsNone(self.now(report).approved_issuer)
        self.set_title(self.deputy, "deputy")
        self.go("report_issue", report)
        report = self.now(report)
        self.assertEqual((report.official_reference, report.approved_issuer), ("4/2/40", Issuer.DEPUTY))

    def test_approver_who_left_the_head_role_gets_his_own_message(self):
        """لا تُضبط له صفة، فلا تطلبها الصفحة؛ والمخرج إعادة الدور."""
        report = self.make_report(ReportState.APPROVED, approved_by=self.deputy)
        User.objects.filter(pk=self.deputy.pk).update(role=make_role("supervisor"), head_title="")
        for lang, message in FORMER_HEAD.items():
            with self.subTest(lang=lang):
                page = self.page(report, prefix="" if lang == "ar" else "/en")
                self.assertContains(page, message)
                self.assertNotContains(page, reverse("reports:report_issue", args=[report.pk]))
        response = self.go("report_issue", report)
        self.assertContains(response, FORMER_HEAD["ar"])
        self.assertNotContains(response, UNSET_TITLE)
        self.assertNotIssued(report)

    def change_role(self, user, role, admins):
        """الطريق الموثّق في docs/deployment.md: طلب، فاعتماد، فتنفيذ، من ثلاثة حسابات مختلفة."""
        requester, approver, executor = admins
        data = {"request_type": "change_role", "target_username": user.username, "target_role": make_role(role).pk, "reason": "إصدار تقرير"}
        self.as_user(requester).post(reverse("accounts:admin_access_requests"), data)
        row = AccessRequest.objects.get(status=AccessRequest.STATUS_PENDING)
        self.as_user(approver).post(reverse("accounts:admin_access_request_decide", args=[row.pk]), {"decision": "approve"})
        self.as_user(executor).post(reverse("accounts:admin_access_request_execute", args=[row.pk]))
        self.assertEqual(self.now(user).role.code, role)

    def test_returning_the_role_for_a_while_lets_the_report_issue(self):
        report = self.make_report(ReportState.APPROVED, approved_by=self.deputy)
        division = Division.CONTROL
        User.objects.filter(pk=self.deputy.pk).update(role=make_role("supervisor"), head_title="", division=division)
        admins = [self.sysadmin, make_user("sysadmin2", "sysadmin"), make_user("sysadmin3", "sysadmin")]
        self.change_role(self.deputy, "head", admins)
        self.assertContains(self.page(report), UNSET_TITLE)
        self.as_user(self.sysadmin).post(
            reverse("accounts:admin_user_head_title", args=[self.deputy.pk]), {"head_title": "deputy"}
        )
        self.go("report_issue", report)
        self.assertEqual(self.now(report).official_reference, "4/2/40")
        self.change_role(self.deputy, "supervisor", admins)
        former = self.now(self.deputy)
        self.assertEqual((former.head_title, former.division), ("", division))
        another = make_user("another", "head", head_title="deputy")
        enable_mfa(another)
        self.corrected(report, approver=another)

    def test_missing_opening_blocks_issue(self):
        report = self.approved_report()
        RegisterCounter.objects.filter(direction=Direction.OUTGOING).update(opening_number=None)
        self.assertContains(self.go("report_issue", report), NOT_OPEN)
        self.assertNotIssued(report)

    def test_card_number_in_the_subject_blocks_issue(self):
        type(self.engagement).objects.filter(pk=self.engagement.pk).update(title_ar=f"مهمة {TEST_CARD}")
        report = self.approved_report()
        self.assertContains(self.go("report_issue", report), "رقم بطاقة")
        self.assertNotIssued(report)

    def test_long_title_is_shortened_in_the_subject(self):
        type(self.engagement).objects.filter(pk=self.engagement.pk).update(title_ar="س" * 300)
        self.assertLessEqual(len(self.entry_of(self.issued_report()).subject), 500)

    def test_second_issue_is_refused(self):
        report = self.issued_report()
        self.assertEqual(self.go("report_issue", report).status_code, 403)
        self.assertEqual(self.last_number(), 40)

    def test_letters_and_reports_share_one_sequence(self):
        self.assertEqual(self.issued_report().official_reference, "4/1/40")
        self.assertEqual(self.approved().reference, "4/1/41")
        self.assertEqual(self.issued_report(self.deputy).official_reference, "4/2/42")

    def test_year_of_the_number_is_the_year_of_issue(self):
        first, second = self.approved_report(), self.approved_report()
        self.at(LAST_MINUTE)
        self.go("report_issue", first)
        self.at(MIDNIGHT)
        self.go("report_issue", second)
        self.assertEqual((self.now(first).official_reference, self.now(first).official_dated_on), ("4/1/40", date(2026, 12, 31)))
        self.assertEqual((self.now(second).official_reference, self.now(second).official_dated_on), ("4/1/1", date(2027, 1, 1)))
        self.assertEqual([self.entry_of(report).year for report in (first, second)], [2026, 2027])

    def test_annual_report_has_an_entry_without_engagement(self):
        report = self.make_report(ReportState.APPROVED, report_type=ReportType.ANNUAL_INTERNAL_AUDIT, engagement=None)
        self.go("report_issue", report)
        entry = self.entry_of(report)
        self.assertEqual((entry.engagement, entry.reference), (None, "4/1/40"))
        self.assertIn("2026", entry.subject)

    def test_management_pack_takes_no_number(self):
        self.as_user(self.director).post(reverse("reports:management_pack_generate"), {"year": 2026, "channel": "تسليم مباشر"})
        pack = PeriodicReport.objects.get(report_type=ReportType.MANAGEMENT_PACK)
        self.assertEqual((pack.official_reference, pack.has_internal_number), ("", True))
        self.assertEqual((Entry.objects.count(), self.last_number()), (0, 39))


class RollbackTests(ReportTestCase):
    """أي فشل يُرجع كل شيء: الرقم والحالة والقيد والنسخة والملف (المعياران 2 و17)."""

    def issue_failing(self, error=Boom):
        report = self.approved_report()
        with self.assertRaises(error):
            self.go("report_issue", report)
        return report

    def test_pdf_failure_consumes_no_number(self):
        with mock.patch("apps.reports.pdf.html_to_pdf", side_effect=Boom):
            report = self.issue_failing()
        self.assertNotIssued(report)
        self.go("report_issue", report)
        self.assertEqual(self.now(report).official_reference, "4/1/40")

    def test_failure_after_the_file_is_written_leaves_nothing(self):
        real = auditlog.record

        def failing_on(code):
            def record(event_code, **kwargs):
                if event_code == code:
                    raise Boom
                return real(event_code, **kwargs)

            return record

        cases = {
            "صف النسخة": mock.patch.object(ReportVersion, "save", side_effect=Boom),
            "حدث القيد": mock.patch("apps.correspondence.common.auditlog.record", side_effect=failing_on("entry_report_issued")),
            "حدث التقرير": mock.patch("apps.reports.views.record", side_effect=failing_on("report_issued")),
            "التنبيه": mock.patch("apps.notifications.service.notify_report_issued", side_effect=Boom),
        }
        for label, patcher in cases.items():
            with self.subTest(label):
                report = self.approved_report()
                with patcher, self.assertRaises(Boom):
                    self.go("report_issue", report)
                self.assertNotIssued(report)

    def test_worker_timeout_leaves_no_file(self):
        report = self.approved_report()
        with mock.patch("apps.notifications.service.notify_report_issued", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.go("report_issue", report)
        self.assertNotIssued(report)

    def test_failed_correction_leaves_the_entry_and_files_as_they_were(self):
        report = self.issued_report()
        self.sign_version(report, 1)
        self.at(JANUARY)
        self.go("report_correct", report, reason="تصويب")
        approve = reverse("reports:correction_approve", args=[report.corrections.get().pk])
        before, files = Entry.objects.values().get(kind=Kind.REPORT), self.stored()
        for target in ("apps.reports.corrections.record", "apps.correspondence.common.auditlog.record"):
            with self.subTest(target), mock.patch(target, side_effect=Boom), self.assertRaises(Boom):
                self.as_user(self.deputy).post(approve)
            self.assertEqual((Entry.objects.values().get(kind=Kind.REPORT), self.stored()), (before, files))
            self.assertEqual((self.now(report).state, report.versions.count()), (ReportState.ISSUED, 1))

    @skipUnlessDBFeature("has_select_for_update")
    def test_rows_are_locked_in_order_before_the_first_event(self):
        report = self.approved_report()
        client = self.as_user(self.director)
        # وكتاب الانتهاء بمعاملة تليه: ترتيبها في tests/test_correspondence_end_letters.py
        with CaptureQueriesContext(connection) as captured, mock.patch("apps.reports.views.create_end_draft", return_value=None):
            client.post(reverse("reports:report_issue", args=[report.pk]))
        assert_rows_locked_before_first_event(self, captured)
        self.assertEqual(self.locked_tables(captured), [
            "engagements_engagement", "reports_periodicreport", "correspondence_registercounter",
        ])
        with CaptureQueriesContext(connection) as captured:
            client.post(reverse("reports:report_correct", args=[report.pk]), {"reason": "تصويب"})
        assert_rows_locked_before_first_event(self, captured)
        # التقديم لا يمس السجل؛ وترتيب الاعتماد في tests/test_report_corrections.py
        self.assertEqual(self.locked_tables(captured), ["engagements_engagement", "reports_periodicreport"])
        with CaptureQueriesContext(connection) as captured:
            client.post(reverse("reports:report_approve", args=[self.make_report().pk]))
        assert_rows_locked_before_first_event(self, captured)

    def locked_tables(self, captured):
        locks = [query["sql"] for query in captured.captured_queries if " FOR UPDATE" in query["sql"]]
        tables = [re.search(r'FROM "(\w+)"', sql)[1] for sql in locks]
        return [table for table in tables if not table.startswith(("auditlog_", "django_"))]


class CorrectionTests(ReportTestCase):
    def test_correction_keeps_reference_and_awaits_new_signed_copy(self):
        report = self.issued_report()
        first = self.sign_version(report, 1)
        self.assertFalse(self.is_awaiting(report))
        self.set_title(self.director, "")  # لا يعيد التصحيح قراءة صفة معتمد الأصل
        report = self.corrected(report)
        self.assertEqual((report.official_reference, report.approved_issuer), ("4/1/40", Issuer.DIRECTOR))
        self.assertTrue(self.is_awaiting(report))
        self.assertEqual((Entry.objects.filter(kind=Kind.REPORT).count(), self.last_number()), (1, 40))
        self.assertIn("4/1/40", text_of(self.rendered[-1]))
        self.set_title(self.director, "director")
        page = text_of(self.get(self.director, "entry_detail", self.entry_of(report).pk).content.decode())
        self.assertIn("النسخة الموقّعة · نسخة التقرير 1", page)
        second = self.sign_version(report, 2)
        self.assertFalse(self.is_awaiting(report))
        self.assertEqual((first.report_version.version_no, second.report_version.version_no), (1, 2))
        self.assertEqual(self.entry_of(report).files.count(), 2)

    def test_signed_copy_of_v1_uploaded_after_v2_does_not_complete_v2(self):
        report = self.corrected(self.issued_report())
        self.sign_version(report, 1)
        self.assertTrue(self.is_awaiting(report))
        self.sign_version(report, 2)
        self.assertFalse(self.is_awaiting(report))

    def test_version_of_another_report_or_watermarked_is_refused(self):
        report, other = self.issued_report(), self.issued_report()
        entry = self.entry_of(report)
        draft = self.version(report, 9, is_watermarked=True)
        for version in (self.version_of(other, 1), draft):
            self.assertRefused(self.sign, entry, self.director, report_version_id=version.pk)
        self.assertTrue(self.is_awaiting(report))

    def test_correction_of_archived_report_returns_it_to_open(self):
        report = self.issued_report()
        self.sign_version(report, 1)
        self.at(JANUARY)
        entry = self.entry_of(report)
        self.assertEqual(self.groups()[entry.pk], "archived")
        report = self.corrected(report)
        entry = self.entry_of(report)
        self.assertEqual(self.groups()[entry.pk], "open_from_previous")
        self.assertEqual((entry.reference, entry.year, entry.reopened_at), ("4/1/40", 2026, JANUARY))
        self.assertIn("2", entry.reopen_reason)
        self.assertNotIn("تصويب جدول", entry.reopen_reason)
        self.sign_version(report, 1)
        self.assertEqual(self.groups()[entry.pk], "open_from_previous")
        self.sign_version(report, 2)
        self.assertEqual(self.groups()[entry.pk], "archived")
        self.assertIsNone(self.entry_of(report).reopened_at)

    def test_corrected_report_cannot_be_rearchived_before_its_signed_copy(self):
        report = self.issued_report()
        self.sign_version(report, 1)
        self.at(JANUARY)
        report = self.corrected(report)
        entry = self.entry_of(report)
        self.assertFalse(outgoing.allowed_actions(self.director, entry)["rearchive"])
        with self.assertRaisesMessage(ValidationError, "ينتظر هذا القيد نسخته الموقّعة"):
            self.rearchive(entry)
        self.sign_version(report, 1)
        with self.assertRaisesMessage(ValidationError, "ينتظر هذا القيد نسخته الموقّعة"):
            self.rearchive(entry)

    def test_correction_keeps_the_reason_of_a_manual_reopening(self):
        report = self.issued_report()
        self.sign_version(report, 1)
        self.at(JANUARY)
        self.reopen(self.entry_of(report), "ورد ملحق")
        self.corrected(report)
        self.assertEqual(self.entry_of(report).reopen_reason, "ورد ملحق")

    def test_correction_in_its_own_year_or_before_signing_is_not_a_reopening(self):
        signed, waiting = self.issued_report(), self.issued_report()
        self.sign_version(signed, 1)
        self.assertIsNone(self.entry_of(self.corrected(signed)).reopened_at)
        self.at(JANUARY)
        self.assertIsNone(self.entry_of(self.corrected(waiting)).reopened_at)

    def test_second_correction_changes_nothing_but_the_awaited_version(self):
        report = self.issued_report()
        self.sign_version(report, 1)
        self.at(JANUARY)
        report = self.corrected(self.corrected(report))
        entry = self.entry_of(report)
        self.assertEqual((entry.reopened_at, entry.reference), (JANUARY, "4/1/40"))
        self.sign_version(report, 2)
        self.assertTrue(self.is_awaiting(report))
        self.assertEqual({event.detail["version_no"] for event in self.events("entry_report_corrected")}, {2, 3})

    def test_correction_event_does_not_carry_the_reason(self):
        report = self.corrected(self.issued_report(), reason="سبب مفصّل")
        self.assertNotIn("سبب مفصّل", str(self.events("entry_report_corrected").get().detail))
        self.assertEqual(self.events("report_corrected").get().detail["reason"], "سبب مفصّل")
        self.assertEqual(report.versions.count(), 2)

    def test_legacy_issued_report_keeps_number_without_entry_even_when_corrected(self):
        report = self.make_report(ReportState.ISSUED, report_number=77)
        self.version(report, 1)
        self.assertEqual((report.display_number, report.has_internal_number), ("2026/77", False))
        report = self.corrected(report)
        self.assertEqual((report.display_number, report.official_reference, report.approved_issuer), ("2026/77", "", None))
        self.assertEqual((Entry.objects.count(), self.last_number()), (0, 39))
        self.assertIn("رقم التقرير: 2026/77", text_of(self.rendered[-1]))
        response = self.as_user(self.director).get(reverse("reports:report_pdf", args=[report.pk]))
        self.assertIn('filename="report_2026_77_v2.pdf"', response["Content-Disposition"])
        self.assertNotContains(self.page(report), "رقم داخلي")


class ModelTests(ReportTestCase):
    def test_reference_is_write_once(self):
        report = self.issued_report()
        for field, value in (
            ("official_reference", "4/1/41"),
            ("official_reference", ""),
            ("official_dated_on", date(2026, 12, 1)),
            ("official_dated_on", None),
            ("approved_issuer", Issuer.DEPUTY),
            ("approved_issuer", None),
            ("approved_at", JANUARY),
            ("approved_at", None),
        ):
            with self.subTest(field=field, value=value):
                changed = self.now(report)
                setattr(changed, field, value)
                with self.assertRaises(ValidationError):
                    changed.save()
        self.now(report).save()

    def test_number_is_first_written_only_by_issuing(self):
        legacy, approved = self.make_report(ReportState.ISSUED), self.make_report(ReportState.APPROVED)
        for report in (legacy, approved):
            report.official_reference, report.official_dated_on, report.approved_issuer = "4/1/5", date(2026, 12, 1), 1
            with self.assertRaises(ValidationError):
                report.save()
        legacy = self.now(legacy)
        legacy.approved_issuer = 1
        with self.assertRaises(ValidationError):
            legacy.save()
        for report in (legacy, approved):  # وقت الاعتماد لا يُختلق بعده، ولو عند الإصدار
            report = self.now(report)
            report.approved_at = DECEMBER
            if report.state == ReportState.APPROVED:
                report.state = ReportState.ISSUED
            with self.assertRaises(ValidationError):
                report.save()

    def test_number_date_and_issuer_are_kept_together_by_the_database(self):
        """بإدراج صف جديد: التعديل يرفضه قبل القيد محفِّز reports/0009 على PostgreSQL."""
        values = PeriodicReport.objects.filter(pk=self.make_report(ReportState.APPROVED).pk).values().get()
        for changes in (
            {"official_reference": "4/1/5"},
            {"official_dated_on": date(2026, 12, 1)},
            {"official_reference": "4/1/5", "official_dated_on": date(2026, 12, 1)},
            {"approved_issuer": 3},
        ):
            row = PeriodicReport(**{**values, "id": uuid.uuid4(), **changes})
            with self.subTest(changes), self.assertRaisesRegex(IntegrityError, "report_reference_has|report_approved_issuer"), transaction.atomic():
                PeriodicReport.objects.bulk_create([row])

    def test_frozen_snapshot_hash_is_unchanged_by_the_number(self):
        report = self.approved_report()
        content, sha = report.approved_content, report.approved_content_sha256
        self.go("report_issue", report)
        report = self.now(report)
        self.assertEqual((report.approved_content, report.approved_content_sha256), (content, sha))
        self.assertEqual(pdf_service.snapshot_sha256(report.approved_content), sha)
        self.assertEqual(self.version_of(report, 1).content_sha256, sha)
        self.assertNotIn("4/1/40", str(content))

    def test_service_refuses_a_report_that_is_not_approved(self):
        from apps.correspondence import services

        with self.assertRaises(ValidationError), transaction.atomic():
            with services.issue_report_entry(self.make_report(), actor=self.director, ip=IP):
                self.fail("تقرير غير معتمد لا يأخذ رقماً")
        self.assertEqual(self.last_number(), 39)

    def test_service_refuses_when_the_report_does_not_carry_the_number(self):
        from apps.correspondence import services

        def nothing(report, entry):
            pass

        def another_number(report, entry):
            report.state, report.official_reference, report.official_dated_on = ReportState.ISSUED, "4/1/99", entry.dated_on
            report.save()

        def unsaved(report, entry):
            report.official_reference = entry.reference

        for body in (nothing, another_number, unsaved):
            with self.subTest(body.__name__):
                report = self.approved_report()
                before = self.events("report_approved").count()
                with self.assertRaises(RuntimeError), transaction.atomic():
                    with services.issue_report_entry(report, actor=self.director, ip=IP) as (entry, _issued_at):
                        body(report, entry)
                self.assertNotIssued(report)
                self.assertEqual(self.events("report_approved").count(), before)


class DisplayTests(ReportTestCase):
    def pdf_name(self, report):
        response = self.as_user(self.director).get(reverse("reports:report_pdf", args=[report.pk]))
        return re.search(r'filename="([^"]+)"', response["Content-Disposition"])[1]

    def search(self, query, actor=None):
        response = self.as_user(actor or self.director).get(reverse("core:search"), {"q": query})
        return [row for group in response.context["groups"] if group["kind"] == "report" for row in group["rows"]], response

    def test_number_everywhere(self):
        report = self.approved_report(report_number=77)
        with self.captureOnCommitCallbacks(execute=True):
            self.go("report_issue", report)
        report = self.now(report)
        client = self.as_user(self.director)
        engagement = client.get(reverse("engagements:engagement_detail", args=[self.engagement.pk]), {"tab": "report"})
        shown = {
            "القائمة": client.get(reverse("reports:list")),
            "التفاصيل": self.page(report),
            "البحث": self.search("4/1/40")[1],
            "المهمة": engagement,
        }
        for label, response in shown.items():
            with self.subTest(label):
                self.assertContains(response, "<bdi>4/1/40</bdi>")
                self.assertContains(response, "<bdi>2026/12/20</bdi>")
                self.assertNotContains(response, "2026/77")
                self.assertNotContains(response, "رقم داخلي")
        note = Notification.objects.filter(event_code=Event.REPORT_ISSUED).first()
        self.assertEqual(reference_for(note), "4/1/40 · 2026/12/20")
        self.assertEqual(str(report).split(" — ")[1], "4/1/40 · 2026/12/20")
        self.assertEqual(self.pdf_name(report), "4-1-40-2026.pdf")
        self.assertTrue(self.version_of(report, 1).file.name.endswith("/4-1-40-2026.pdf"))
        report = self.corrected(report)
        self.assertEqual(self.pdf_name(report), "4-1-40-2026-v2.pdf")
        self.assertTrue(self.version_of(report, 2).file.name.endswith("/4-1-40-2026-v2.pdf"))

    def test_protected_copy_is_named_by_the_number(self):
        report = self.issued_report()
        self.go("report_distribute", report, recipient_entity="compliance", channel="تسليم مباشر", distributed_on="2026/12/20")
        distribution = self.version_of(report, 1).distributions.get()
        response = self.as_user(self.director).get(reverse("reports:distribution_download", args=[distribution.pk]))
        self.assertIn('filename="distribution_4-1-40-2026.pdf"', response["Content-Disposition"])

    def test_unissued_report_labelled_internal(self):
        for report in (self.make_report(ReportState.DRAFT, report_number=77), self.approved_report(report_number=78)):
            with self.subTest(report.state):
                self.assertTrue(report.has_internal_number)
                number = f"2026/{report.report_number}"
                self.assertEqual(report.display_number, number)
                for response in (self.page(report), self.as_user(self.director).get(reverse("reports:list")), self.search(number)[1]):
                    self.assertIn(f"رقم داخلي {number}", text_of(response.content.decode()))
                self.assertTrue(self.pdf_name(report).startswith("report_2026_"))
                self.assertNotIn(number, self.rendered[-1])  # خانة رقم التقرير في النموذج للرسمي وحده
        english = self.as_user(self.director).get("/en/reports/")
        self.assertContains(english, "Internal number")

    def test_search_by_number(self):
        official, internal = self.issued_report(report_number=77), self.make_report(report_number=40)
        for query, found in {
            "4/1/40": [official],
            "٤/١/٤٠": [official],
            " 4 / 1 / 40 ": [official],
            "4/2/40": [],
            "40": [official, internal],
            "2026/40": [internal],
            "2026/77": [],  # بعد الإصدار الرقم الرسمي وحده
            "77": [],
            "2026": [official, internal],
            "4-1-40-2026": [official],
            "٤-١-٤٠-٢٠٢٦": [official],
            "4-1-40-2026-v2": [official],
            "4-1-40-2025": [],
            "4-1-40": [],
            "99999999999999999999": [],
            "4/1/99999999999999999999": [],
            "2026/99999999999999999999": [],
            "4-1-99999999999999999999-2026": [],
            "9999999999": [],
            "تقرير": [],
        }.items():
            with self.subTest(query):
                self.assertCountEqual(self.search(query)[0], found)

    def test_sort_by_number_is_numeric(self):
        self.reach(8)
        reports = [self.issued_report() for _ in range(3)]  # 4/1/9 و4/1/10 و4/1/11
        draft = self.make_report(ReportState.DRAFT)
        client = self.as_user(self.director)
        for direction, expected in (("asc", [draft, *reports]), ("desc", [*reversed(reports), draft])):
            response = client.get(reverse("reports:list"), {"sort": "number", "dir": direction})
            self.assertEqual(list(response.context["page_obj"].object_list), expected)

    def reach(self, number):
        RegisterCounter.objects.filter(direction=Direction.OUTGOING).update(last_number=number)

    def test_entry_page_describes_a_report_not_a_letter(self):
        report = self.issued_report()
        self.sign_version(report, 1)
        self.corrected(report)
        page = self.get(self.director, "entry_detail", self.entry_of(report).pk)
        # الرقم مطبوع في الملف فلا يُكتب بخط اليد؛ والحالة كما في السجل: صدر ثم ينتظر نسخة التصحيح
        self.assertContains(page, "اطبع آخر نسخة من ملف التقرير الرسمي")
        self.assertNotContains(page, "اكتب الرقم والتاريخ على الكتاب الورقي")
        self.assertContains(page, "بانتظار النسخة الموقّعة")
        self.assertNotContains(page, "<h2>الكتاب</h2>")
        self.assertContains(self.as_user(self.director).get(f"/en{self.link_of(report)}"), "Report number")

    def link_of(self, report):
        return reverse("correspondence:entry_detail", args=[self.entry_of(report).pk])

    def test_register_entry_page_of_a_report(self):
        report = self.issued_report()
        page = self.get(self.director, "entry_detail", self.entry_of(report).pk)
        self.assertContains(page, reverse("reports:report_detail", args=[report.pk]))
        self.assertNotContains(page, "لا ملف في هذا القيد")
        self.assertContains(page, "division_head")
        self.assertContains(page, "إدراج تقرير في سجل الصادر")
        self.assertContains(page, 'data-variant="primary" hx-boost="false" data-discloses href="#upload-signed"')
        self.sign_version(report, 1)
        page = self.get(self.director, "entry_detail", self.entry_of(report).pk)
        self.assertNotContains(page, 'data-variant="primary" hx-boost="false" data-discloses href="#upload-signed"')
        self.corrected(report)
        page = self.get(self.director, "entry_detail", self.entry_of(report).pk)
        self.assertContains(page, 'data-variant="primary" hx-boost="false" data-discloses href="#upload-signed"')


class WithdrawalTests(ReportTestCase):
    """سحب نسخة موقّعة رُفعت بالخطأ على قيد تقرير كما في الكتب (§9 و§12.1)، وتبقى لكل نسخة من التقرير واحدة."""

    def withdraw(self, row, actor=None, reason="ملف خاطئ"):
        return outgoing.withdraw_file(row.pk, reason, actor=actor or self.director, ip=IP)

    def offered(self, actor, report):
        """المعروض سحبه في الصفحة؛ ويُثبت لكل ملف أن الخدمة تقبله إن عُرض وترفضه إن لم يُعرض."""
        entry = self.entry_of(report)
        html = self.get(actor, "entry_detail", entry.pk).content.decode()
        offered = []
        for row in EntryFile.objects.filter(entry=entry, withdrawal__isnull=True):
            shown = f'action="{reverse("correspondence:file_withdraw", args=[row.pk])}"' in html
            try:
                with transaction.atomic():
                    self.withdraw(row, actor)
                    transaction.set_rollback(True)
                accepted = True
            except (ValidationError, PermissionDenied):
                accepted = False
            self.assertEqual(shown, accepted, (actor.username, row.pk))
            if shown:
                offered.append(row)
        return offered

    def sign_by(self, actor, report, number=1):
        return self.sign(self.entry_of(report), actor, report_version_id=self.version_of(report, number).pk)

    def test_uploader_or_heads_withdraw_a_wrong_copy_with_a_reason(self):
        report = self.issued_report()
        wrong = self.sign_by(self.member_auditor, report)
        for user in (self.member_auditor, self.director, self.deputy):
            self.assertEqual(self.offered(user, report), [])  # آخر نسخة: البديل أولاً
        self.assertRefused(self.withdraw, wrong)
        right = self.sign_by(self.director, report)
        self.assertCountEqual(self.offered(self.member_auditor, report), [wrong])
        self.assertCountEqual(self.offered(self.division_head, report), [])
        for user in (self.director, self.deputy):
            self.assertCountEqual(self.offered(user, report), [wrong, right])
        self.assertRefused(self.withdraw, wrong, reason=" ")
        with self.assertRaises(PermissionDenied):
            self.withdraw(wrong, self.division_head)
        withdrawal = self.withdraw(wrong, self.member_auditor)
        self.assertEqual((withdrawal.by, withdrawal.reason), (self.member_auditor, "ملف خاطئ"))
        self.assertEqual(self.events("correspondence_file_withdrawn").count(), 1)
        self.assertFalse(self.is_awaiting(report))
        self.assertRefused(self.withdraw, right)
        self.assertEqual(self.entry_of(report).status, Status.ISSUED)

    def test_each_version_keeps_one_signed_copy(self):
        report = self.issued_report()
        first = self.sign_by(self.director, report)
        report = self.corrected(report)
        second = self.sign_by(self.director, report, 2)
        self.assertEqual(self.offered(self.director, report), [])  # نسخة لكل إصدار
        for row in (first, second):
            with self.assertRaisesMessage(ValidationError, "آخر نسخة موقّعة"):
                self.withdraw(row)
        clearer = self.sign_by(self.director, report, 1)
        self.assertCountEqual(self.offered(self.director, report), [first, clearer])
        self.withdraw(first)
        self.assertEqual(self.offered(self.director, report), [])
        self.assertFalse(self.is_awaiting(report))

    def test_only_heads_withdraw_after_a_reopening_or_a_correction_that_reopened(self):
        for reopen in (lambda report: self.reopen(self.entry_of(report), "ورد ملحق"), self.corrected):
            with self.subTest(reopen):
                self.at(DECEMBER)
                report = self.issued_report()
                rows = [self.sign_by(self.member_auditor, report) for _ in range(2)]
                self.assertCountEqual(self.offered(self.member_auditor, report), rows)
                self.at(JANUARY)
                self.assertEqual(self.offered(self.director, report), [])  # مؤرشف
                reopen(report)
                self.assertEqual(self.offered(self.member_auditor, report), [])
                self.assertCountEqual(self.offered(self.director, report), rows)
                with self.assertRaises(PermissionDenied):
                    self.withdraw(rows[0], self.member_auditor)

    def test_withdrawal_page_works_in_both_languages(self):
        report = self.issued_report()
        wrong, _right = self.sign_by(self.director, report), self.sign_by(self.director, report)
        for prefix in ("", "/en"):
            page = self.as_user(self.director).get(prefix + reverse("correspondence:entry_detail", args=[self.entry_of(report).pk]))
            self.assertContains(page, reverse("correspondence:file_withdraw", args=[wrong.pk]))
        self.as_user(self.director).post(reverse("correspondence:file_withdraw", args=[wrong.pk]), {"reason": "ملف خاطئ"})
        self.assertTrue(EntryFile.objects.filter(pk=wrong.pk, withdrawal__isnull=False).exists())


class BoundaryTests(SimpleTestCase):
    def test_reports_import_only_the_services_of_the_register(self):
        for path in (Path(settings.BASE_DIR) / "apps/reports").glob("*.py"):
            modules = re.findall(r"^\s*(?:from|import) (apps\.correspondence\S*)", path.read_text(encoding="utf-8"), re.M)
            self.assertLessEqual(set(modules), {"apps.correspondence.services"}, path.name)


class WarningTests(ReportTestCase):
    """ما يمنع الإجراء يُعرض لمن يملكه قبل أن يضغط."""

    def action(self, name, report):
        return f'action="{reverse(f"reports:{name}", args=[report.pk])}"'

    def test_unset_title_is_shown_to_the_approver_before_pressing(self):
        report = self.make_report()
        self.assertContains(self.page(report), self.action("report_approve", report))
        self.set_title(self.director, "")
        page = self.page(report)
        self.assertContains(page, UNSET_TITLE)
        self.assertNotContains(page, self.action("report_approve", report))
        self.assertNotContains(self.page(report, self.viewer), UNSET_TITLE)

    def test_missing_opening_is_shown_to_the_issuer_before_pressing(self):
        report = self.approved_report()
        page = self.page(report)
        self.assertContains(page, self.action("report_issue", report))
        self.assertNotContains(page, NOT_OPEN)
        RegisterCounter.objects.filter(direction=Direction.OUTGOING).update(opening_number=None)
        page = self.page(report)
        self.assertContains(page, NOT_OPEN)
        self.assertNotContains(page, self.action("report_issue", report))
        self.assertContains(page, reverse("correspondence:opening"))
        self.assertNotContains(self.page(report, self.deputy), reverse("correspondence:opening"))
        self.assertNotContains(self.page(report, self.viewer), NOT_OPEN)

    def test_approver_of_an_old_approval_without_title_is_named(self):
        report = self.make_report(ReportState.APPROVED, approved_by=self.deputy)
        self.set_title(self.deputy, "")
        page = self.page(report)
        self.assertContains(page, UNSET_TITLE)
        self.assertNotContains(page, self.action("report_issue", report))


class VisibilityTests(ReportTestCase):
    """القيد بنطاق السجل، والتقرير بصلاحيته؛ ولا يكشف أحدهما الآخر."""

    def setUp(self):
        super().setUp()
        self.report = self.issued_report()
        self.entry = self.entry_of(self.report)
        self.link = reverse("correspondence:entry_detail", args=[self.entry.pk])

    def test_entry_follows_register_scope(self):
        self.assertEqual(self.who_sees(self.entry), {"director", "deputy", "division_head", "member_auditor"})
        Entry.objects.filter(pk=self.entry.pk).update(classification=Classification.TOP_SECRET)
        # المُعدّ والمراجع بصفتهما الشخصية (§10)
        self.assertEqual(self.who_sees(self.entry), {"director", "deputy", "division_head", "member_auditor"})

    def test_report_page_links_to_the_entry_only_for_those_who_see_it(self):
        for user in (self.director, self.division_head, self.member_auditor):
            with self.subTest(user.username):
                self.assertContains(self.page(self.report, user), self.link)
        for user in (self.viewer, self.other_head, self.other_auditor):
            with self.subTest(user.username):
                page = self.page(self.report, user)
                self.assertContains(page, "<bdi>4/1/40</bdi>")
                self.assertNotContains(page, str(self.entry.pk))
                self.assertNotContains(page, "قيد التقرير في سجل البريد")
                self.assertEqual(self.get(user, "entry_detail", self.entry.pk).status_code, 403 if user == self.viewer else 404)

    def test_auditee_sees_neither(self):
        self.assertEqual(self.page(self.report, self.auditee).status_code, 403)
        self.assertEqual(self.get(self.auditee, "entry_detail", self.entry.pk).status_code, 403)
        self.assertFalse(Notification.objects.filter(recipient=self.auditee).exists())
        response = self.as_user(self.auditee).get(reverse("core:search"), {"q": "4/1/40"})
        self.assertNotContains(response, str(self.report.pk), status_code=response.status_code)

    def test_issue_notifies_about_the_report_not_the_entry(self):
        self.assertFalse(Notification.objects.filter(target_type="correspondence").exists())
        self.assertEqual(
            set(Notification.objects.filter(event_code=Event.REPORT_ISSUED).values_list("target_id", flat=True)), {str(self.report.pk)}
        )

    def test_entry_page_hides_the_report_link_without_report_permission(self):
        report_link = reverse("reports:report_detail", args=[self.report.pk])
        self.assertContains(self.get(self.member_auditor, "entry_detail", self.entry.pk), report_link)
        real = User.has_permission
        with mock.patch.object(User, "has_permission", lambda user, code: code != "reports.view_all" and real(user, code)):
            page = self.get(self.member_auditor, "entry_detail", self.entry.pk)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, report_link)

    def test_both_languages(self):
        for prefix, text in (("", "قيد التقرير في سجل البريد"), ("/en", "Mail register entry")):
            page = self.page(self.report, prefix=prefix)
            self.assertContains(page, text)
        with translation.override("en"):
            self.assertEqual(self.get(self.director, "entry_detail", self.entry.pk).status_code, 200)


@skipUnless(connection.vendor == "postgresql", "يتطلب قفل الصفوف في PostgreSQL")
class ConcurrencyTests(TransactionTestCase):
    """اعتماد كتاب مع إصدار تقرير: رقمان متتاليان مختلفان بلا تجمّد (المعياران 2 و12)."""

    def setUp(self):
        call_command("seed_roles")
        for patcher in (
            mock.patch("django.utils.timezone.now", return_value=DECEMBER),
            mock.patch("apps.reports.pdf.html_to_pdf", side_effect=fake_pdf([])),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        open_register()
        media = tempfile.mkdtemp(prefix="correspondence-reports-")
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.director, self.deputy = make_user("director", "head"), make_user("deputy", "head", head_title="deputy")
        self.preparer = make_user("preparer", "auditor", division=Division.IT_PAYMENT_SYSTEMS)
        self.reviewer = make_user("reviewer", "supervisor", division=Division.IT_PAYMENT_SYSTEMS)
        self.engagement = self.make_engagement()

    def make_engagement(self):
        from apps.engagements.models import Engagement
        from apps.universe.models import AuditableEntity, EntityType

        return Engagement.objects.create(
            engagement_year=2026, sequence=1, quarter="q4", is_unscheduled=True, commission_ref="تكليف",
            division=Division.IT_PAYMENT_SYSTEMS, title_ar="مهمة", engagement_type="technical", audit_method="desk",
            linked_entity=AuditableEntity.objects.create(name_ar="جهة", entity_type=EntityType.values[0]),
            lead_supervisor=self.director,
        )

    def report(self, number):
        """معتمد بمساره الفعلي: إرسال فمراجعة فاعتماد."""
        report = PeriodicReport.objects.create(
            report_type=ReportType.ENGAGEMENT_RESULTS, engagement=self.engagement, period_year=2026, report_number=number,
            created_by=self.preparer, **REPORT_DETAILS,
        )
        for view, actor in (
            (report_views.report_submit_review, self.preparer),
            (report_views.report_review, self.reviewer),
            (report_views.report_approve, self.director),
        ):
            self.issuing(report, view, actor)()
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.APPROVED)
        return report

    def letter(self):
        entry = outgoing.create_ready(
            letter_data(engagement=self.engagement), other_pdf(), actor=self.director, ip=IP, pan_attestation=True
        )
        seen = seen_now(entry)
        outgoing.submit(entry.pk, actor=self.director, ip=IP, reviewer=self.reviewer, **seen)
        outgoing.review(entry.pk, actor=self.reviewer, ip=IP, **seen)
        return lambda: outgoing.approve(entry.pk, actor=self.director, ip=IP, **seen)

    def issuing(self, report, view=report_views.report_issue, actor=None, **data):
        def post():
            request = RequestFactory().post("/", data)
            request.user = User.objects.get(pk=(actor or self.director).pk)
            request._messages = CookieStorage(request)
            view(request, report.pk)

        return post

    def numbers(self):
        return sorted(Entry.objects.filter(number__isnull=False).values_list("number", flat=True))

    def test_letter_approval_with_report_issue(self):
        for round_number in range(1, 6):
            report = self.report(round_number)
            self.assertEqual(race(self.letter(), self.issuing(report)), ["ok", "ok"])
            report.refresh_from_db()
            self.assertEqual(report.official_reference, Entry.objects.get(report=report).reference)
        self.assertEqual(self.numbers(), list(range(1, 11)))

    def test_one_report_issued_twice_takes_one_number(self):
        report = self.report(1)
        self.assertCountEqual(race(self.issuing(report), self.issuing(report), refused=PermissionDenied), ["ok", "refused"])
        self.assertEqual((self.numbers(), report.versions.count()), ([1], 1))

    def test_two_reports_issued_together_take_consecutive_numbers(self):
        seed_letter_templates()
        for first in (1, 3, 5):
            reports = [self.report(first), self.report(first + 1)]
            self.assertEqual(race(*map(self.issuing, reports)), ["ok", "ok"])
            for report in reports:
                report.refresh_from_db()
                self.assertEqual(report.official_reference, Entry.objects.get(report=report).reference)
            if first == 1:  # وكتاب انتهاء واحد، عن أحد أول تقريرين مهما أُصدر بعدهما
                letter = Entry.objects.get(kind=Kind.END)
                self.assertIn(letter.about_report, reports)
            self.assertEqual(Entry.objects.get(kind=Kind.END), letter)
        self.assertEqual(self.numbers(), list(range(1, 7)))

    def test_signed_copy_racing_a_correction_never_completes_the_old_version(self):
        report = self.report(1)
        self.issuing(report)()
        entry, version = Entry.objects.get(report=report), report.versions.get()

        def sign():
            outgoing.attach_signed(
                entry.pk, other_pdf("signed.pdf"), actor=self.director, ip=IP, pan_attestation=True, match_attested=True,
                report_version_id=version.pk,
            )

        correction = corrections.submit(report.pk, "تصويب", actor=self.director, ip=IP)
        self.assertEqual(race(sign, lambda: corrections.approve(correction.pk, actor=self.deputy, ip=IP)), ["ok", "ok"])
        self.assertEqual(report.versions.count(), 2)
        self.assertTrue(entries.awaiting_signed_copy(entry))
