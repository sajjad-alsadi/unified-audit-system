"""كتاب انتهاء المهمة: إنشاؤه مع أول تقرير نتائج، وحقوله البنيوية، ومصادره، ونقصه (docs/specs/correspondence.md §6.2 و§6.4 و§7.3)."""
import json
from datetime import timedelta
from importlib import import_module
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.http import Http404
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Division, User
from apps.correspondence import engagement_letters, entries, gaps, outgoing, templating
from apps.correspondence.forms import LetterForm, ReclassifyForm
from apps.correspondence.models import Classification, Entry, GapDismissal, GapKind, Issuer, Kind, Status, TemplateKey
from apps.correspondence.numbering import today
from apps.correspondence.register_pdf import BOTH, render_register_pdf
from apps.engagements.models import Engagement, EngagementStatus
from apps.reports.models import PeriodicReport, ReportState, ReportType
from tests import test_correspondence_gaps, test_correspondence_postgres, test_correspondence_reports
from tests.base import REPORT_DETAILS, assert_rows_locked_before_first_event, make_user, seed_letter_templates
from tests.test_correspondence_composed import PDF, RENDER
from tests.test_correspondence_engagement_letters import REFUSAL, EngagementLetterTestCase, active_version
from tests.test_correspondence_files import TEST_CARD
from tests.test_correspondence_outgoing import IP, seen_now
from tests.test_correspondence_register_pdf import HTML_TO_PDF, cells
from tests.test_correspondence_reports import ReportTestCase, fake_pdf

on_postgres = test_correspondence_postgres.on_postgres
migration = import_module("apps.correspondence.migrations.0010_end_letters")
START_FIELDS = ("عدد_كتاب_البدء", "تاريخ_كتاب_البدء")
REPORT_FIELDS = ("عدد_التقرير", "تاريخ_التقرير")
CREATE_END = "إنشاء مسودة كتاب الانتهاء"
END_WARNING = "تعذر إنشاء مسودة كتاب الانتهاء"
SECOND_REPORT = "سبقه تقرير نتائج آخر لهذه المهمة"
WITHOUT_LETTER = "اكتملت هذه المهمة ولم يُعتمد كتاب انتهائها بعد"
MANUAL = {"manual_reference": "77/س/2024", "manual_reference_on": today() - timedelta(days=90)}
MANUAL_MARK = "مرجع يدوي"
REFILL = "أعد الملء"
NEEDS_REFILL = "يُعاد ملؤه من القالب الحالي"
TOP = Classification.TOP_SECRET


class EndLetterTestCase(EngagementLetterTestCase):
    """`results` يصدر تقرير نتائج من الصفحة، فتُنشأ معه المسودة؛ و`old_report` تقرير صدر قبل السجل، بلا قيد ولا كتاب."""

    make_report, approved_report, now = ReportTestCase.make_report, ReportTestCase.approved_report, ReportTestCase.now
    go, corrected, entry_of = ReportTestCase.go, ReportTestCase.corrected, ReportTestCase.entry_of

    def setUp(self):
        super().setUp()
        self.rendered = []
        patcher = mock.patch("apps.reports.pdf.html_to_pdf", side_effect=fake_pdf(self.rendered))
        patcher.start()
        self.addCleanup(patcher.stop)

    def results(self, engagement=None, actor=None, **fields):
        report = self.approved_report(engagement=engagement or self.engagement, **fields)
        self.response = self.go("report_issue", report, actor)
        report = self.now(report)
        self.assertEqual(report.state, ReportState.ISSUED)
        return report

    def old_report(self, engagement=None, issued_at=None, **fields):
        return self.make_report(
            ReportState.ISSUED, engagement=engagement or self.engagement, issued_at=issued_at or timezone.now() - timedelta(days=30), **fields
        )

    def end(self, engagement=None):
        return self.letters(engagement).get(kind=Kind.END, is_deleted=False)

    def second_head(self):
        """مسؤول آخر للشعبة نفسها، لم يراجع تقريراً ولا شارك في كتاب: يرى بنطاق شعبته وحده."""
        return make_user("second_head", "supervisor", division=self.division_head.division)

    def with_start(self, engagement=None):
        """(كتاب البدء المعتمد، مسودة كتاب الانتهاء) لمهمة صدر تقريرها."""
        engagement = engagement or self.started()
        start = self.approved_start(engagement)
        self.results(engagement)
        return start, self.end(engagement)

    def without_start(self, engagement=None):
        self.results(engagement or self.started())
        return self.end(engagement)

    def create_end(self, report, actor=None):
        actor = User.objects.get(pk=(actor or self.director).pk)
        return engagement_letters.create_end_draft(report.pk, actor=actor, ip=IP)

    def level(self, entry):
        entry = self.fresh(entry)
        return entry.classification, entry.circulation_scope

    def approved_end(self, entry):
        return self.fresh(self.approve(self.submitted(entry, self.director)))

    def gap_kinds(self, user, engagement=None):
        rows = gaps.missing_letters(User.objects.get(pk=user.pk))
        return [row.kind for row in rows if row.engagement == (engagement or self.engagement)]

    def assertNumbers(self, text, start=None, report=None):
        """العددان والتاريخان في مواضعهما من نص القالب."""
        if start:
            self.assertIn(f"كتابنا ذي العدد ({start[0]}) بتاريخ ({start[1]:%Y/%m/%d})", text)
        if report:
            self.assertIn(f"({report[0]}) بتاريخ ({report[1]:%Y/%m/%d})", text)

    def assertGenericRefusal(self, action, *args, **kwargs):
        self.assertEqual(self.assertRefused(action, *args, **kwargs).messages, [REFUSAL])


class CreationTests(EndLetterTestCase):
    def test_scheduled_and_unscheduled_text(self):
        for name, engagement, key in (
            ("scheduled", self.scheduled(), TemplateKey.END_SCHEDULED), ("unscheduled", self.engagement, TemplateKey.END_UNSCHEDULED),
        ):
            with self.subTest(name):
                engagement = self.started(engagement)
                start, entry = self.with_start(engagement)
                report, version = entry.about_report, active_version(key)
                values = templating.engagement_values(engagement) | {
                    "عدد_كتاب_البدء": start.reference, "تاريخ_كتاب_البدء": f"{start.dated_on:%Y/%m/%d}",
                    "عدد_التقرير": report.official_reference, "تاريخ_التقرير": f"{report.official_dated_on:%Y/%m/%d}",
                }
                self.assertEqual(entry.template_version, version)
                for field in ("addressee", "subject", "body"):
                    self.assertEqual(getattr(entry, f"printed_{field}"), templating.fill(getattr(version, field), values), field)
                self.assertEqual(
                    (entry.kind, entry.status, entry.issuer, entry.signatory, entry.purpose, entry.refers_to, entry.engagement),
                    (Kind.END, Status.DRAFT, Issuer.DIRECTOR, self.director, "", start, engagement),
                )
                self.assertEqual(self.participants(entry), set())
                approved = self.approved_end(entry)
                self.assertEqual(self.printed()[0].body, templating.fill(version.body, values))
                self.assertEqual((approved.body, approved.defers_commission_ref), (templating.fill(version.body, values), False))

    def test_report_first_then_letter_numbers_independent(self):
        start, entry = self.with_start()
        report = entry.about_report
        self.assertEqual((start.reference, report.official_reference, entry.reference), ("4/1/40", "4/1/41", ""))
        self.assertEqual(self.approved_end(entry).reference, "4/1/42")
        self.assertEqual(self.now(report).official_reference, "4/1/41")
        self.assertNumbers(self.fresh(entry).body, (start.reference, start.dated_on), ("4/1/41", report.official_dated_on))

    def test_event_is_that_of_a_start_letter(self):
        entry = self.without_start()
        detail = self.events("outgoing_created").get().detail
        expected = {"kind": "end", "purpose": "", "template_version": str(entry.template_version_id), "by_system": True}
        self.assertEqual({key: detail[key] for key in expected}, expected)
        self.assertNotIn(entry.addressee, json.dumps(detail, ensure_ascii=False))

    def test_message_links_to_the_draft(self):
        for prefix, label in (("", "افتح مسودة كتاب الانتهاء"), ("/en", "Open the end letter draft")):
            with self.subTest(prefix=prefix):
                engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                report = self.approved_report(engagement=engagement)
                response = self.as_user(self.director).post(prefix + reverse("reports:report_issue", args=[report.pk]), follow=True)
                link = prefix + reverse("correspondence:entry_detail", args=[self.end(engagement).pk])
                self.assertContains(response, f'<a class="linklike" href="{link}">{label}</a>', html=True)

    def test_page_names_its_sources(self):
        start, entry = self.with_start()
        for prefix, refers, report in (("", "يشير إلى", "تقرير"), ("/en", "Refers to", "Report")):
            page = self.as_user(self.director).get(prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
            for label, source in ((refers, start), (report, self.entry_of(entry.about_report))):
                with self.subTest(prefix=prefix, label=label):
                    self.assertContains(page, f'<dt>{label}</dt><dd><a href="{prefix}{reverse("correspondence:entry_detail", args=[source.pk])}">')

    def test_start_letter_relation_is_its_kind(self):
        start, entry = self.with_start()
        for prefix, label in (("", "كتاب بدء مهمة"), ("/en", "Engagement start letter")):
            with self.subTest(prefix=prefix):
                page = self.as_user(self.director).get(prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
                self.assertEqual([str(row.relation) for row in page.context["linked"] if row == start], [label])

    def test_results_report_without_engagement_is_issued(self):
        """تقرير قديم بلا مهمة: يصدر برسالته العادية، ولا كتاب له ولا تنبيه."""
        report = self.approved_report(engagement=None)
        response = self.go("report_issue", report)
        self.assertEqual(self.messages(response), "صدر التقرير.")
        self.assertEqual(self.now(report).state, ReportState.ISSUED)
        self.assertFalse(Entry.objects.filter(kind=Kind.END).exists())

    def test_only_results_reports_create_it(self):
        self.started()
        report = self.make_report(ReportState.APPROVED, report_type=ReportType.ANNUAL_INTERNAL_AUDIT, engagement=None)
        response = self.go("report_issue", report)
        self.assertIn("صدر التقرير.", self.messages(response))
        self.assertEqual(self.now(report).state, ReportState.ISSUED)
        self.assertFalse(Entry.objects.filter(kind=Kind.END).exists())

    def test_correction_creates_nothing(self):
        self.started()
        report = self.results()
        self.call("delete_draft", self.end(), actor=self.director)
        with mock.patch.object(engagement_letters, "create_end_draft") as create:
            self.corrected(report)
        create.assert_not_called()
        self.assertFalse(self.letters().filter(kind=Kind.END, is_deleted=False).exists())

    def test_second_report_warns_and_keeps_first(self):
        start, entry = self.with_start()
        first = entry.about_report
        self.assertNotIn(SECOND_REPORT, self.messages(self.response))
        second = self.results()
        self.assertIn(SECOND_REPORT, self.messages(self.response))
        self.assertContains(self.response, reverse("correspondence:letter_create"))
        self.assertEqual((self.end(), self.end().about_report), (entry, first))
        # حُذفت المسودة ثم طُلبت بعد الإصدار الثاني: تشير إلى الأول
        self.call("delete_draft", entry, actor=self.director)
        again = self.request(self.director, kind="end")
        self.assertEqual((again.about_report, again.refers_to), (first, start))
        self.assertNotEqual(first, second)

    def test_first_report_is_chosen_by_issue_time_then_key(self):
        self.started()
        at = timezone.now() - timedelta(days=9)
        same = [self.old_report(issued_at=at), self.old_report(issued_at=at)]
        self.old_report(issued_at=at + timedelta(days=1))
        self.make_report(ReportState.APPROVED)
        entry = self.create_end(self.old_report(issued_at=at + timedelta(days=2)))
        self.assertEqual(entry.about_report, min(same, key=lambda report: report.pk))

    def test_repeat_creates_nothing(self):
        entry = self.without_start()
        self.assertIsNone(self.create_end(entry.about_report))
        self.approved_end(self.with_manual(entry))
        self.assertIsNone(self.create_end(entry.about_report))

    def with_manual(self, entry):
        self.update(entry, self.division_head, **MANUAL)
        return self.fresh(entry)

    def test_failure_does_not_stop_issue(self):
        """أي خطأ يُسجَّل ويُحذَّر منه والتقرير صادر، ثم الزر ينشئ الكتاب (18)."""

        def break_the_transaction(*args, **kwargs):
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM no_such_table")

        failures = {
            "template": mock.patch.object(outgoing, "engagement_values", return_value={}),
            "database": mock.patch.object(outgoing, "_record_created", side_effect=break_the_transaction),
        }
        for name, failure in failures.items():
            with self.subTest(name):
                engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                with failure, self.assertLogs("apps.reports.views", "ERROR") as logged:
                    report = self.results(engagement)
                self.assertEqual(self.entry_of(report).status, Status.APPROVED)
                self.assertIn(END_WARNING, self.messages(self.response))
                self.assertNotIn("no_such_table", "".join(line.split("Traceback")[0].splitlines()[0] for line in logged.output))
                self.assertFalse(self.letters(engagement).filter(kind=Kind.END).exists())
                self.assertIn(CREATE_END, self.tab_html(self.division_head, engagement))
                response = self.as_user(self.division_head).post(self.request_url(engagement, "end"), follow=True)
                entry = self.end(engagement)
                self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
                self.assertIn("كتاب الانتهاء", self.messages(response))
                self.assertEqual((entry.created_by, entry.about_report), (self.division_head, report))
                self.assertNotIn(CREATE_END, self.tab_html(self.division_head, engagement))

    def test_report_without_entry(self):
        """تقرير صدر قبل السجل: برقمه القديم وتاريخ إصداره، فلا يبقى نقصه بلا علاج."""
        self.started()
        issued_at = timezone.now() - timedelta(days=40)
        report = self.old_report(issued_at=issued_at)
        self.assertEqual(self.gap_kinds(self.director), ["start", "end"])
        entry = self.request(self.director, kind="end")
        self.assertNumbers(entry.printed_body, report=(report.display_number, timezone.localdate(issued_at)))
        self.assertEqual(self.level(entry), (self.engagement.classification, self.engagement.circulation_scope))
        self.approved_end(self.with_manual(entry))
        self.assertNumbers(self.fresh(entry).body, report=(report.display_number, timezone.localdate(issued_at)))
        self.assertEqual(self.gap_kinds(self.director), ["start"])

    @on_postgres
    def test_rows_are_locked_in_order_before_the_first_event(self):
        """المهمة، ثم كتاب البدء، ثم قيد التقرير؛ عند الإنشاء وعند إعادة الملء."""
        start, entry = self.with_start()
        report, body = entry.about_report, entry.body
        self.call("delete_draft", entry, actor=self.director)
        with CaptureQueriesContext(connection) as captured:
            entry = self.create_end(report)
        self.assertLocked(captured, ["engagements_engagement", "correspondence_entry", "correspondence_entry"])
        self.update(entry, self.division_head, body="نص بلا حقول.")
        with CaptureQueriesContext(connection) as captured:
            self.refill(entry, self.division_head)
        self.assertLocked(captured, ["engagements_engagement", *["correspondence_entry"] * 3])
        self.assertEqual(self.fresh(entry).body, body)

    def assertLocked(self, captured, tables):
        assert_rows_locked_before_first_event(self, captured)
        self.assertEqual(test_correspondence_reports.RollbackTests.locked_tables(self, captured), tables)

    def test_unknown_kind_and_foreign_engagement_are_404(self):
        self.results(self.started())
        for user, kind in ((self.director, "report"), (self.other_auditor, "end")):
            with self.subTest(kind), self.assertRaises(Http404):
                self.request(user, kind=kind)


class ModelTests(EndLetterTestCase):
    def test_one_active_letter(self):
        entry = self.without_start()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Entry.objects.bulk_create([self.copy_of(entry)])
        self.call("delete_draft", entry, actor=self.director)
        Entry.objects.bulk_create([self.copy_of(entry)])

    def copy_of(self, entry, **fields):
        values = {
            "direction": "outgoing", "kind": Kind.END, "status": Status.DRAFT, "issuer": 1, "engagement": entry.engagement,
            "about_report": entry.about_report, "addressee": "أ", "subject": "ب", "body": "ج", "created_by": self.director, **fields,
        }
        return Entry(**values)

    def test_constraints(self):
        entry = self.without_start()
        self.call("delete_draft", entry, actor=self.director)
        on = MANUAL["manual_reference_on"]
        start = self.system_letter()
        for name, fields in {
            "no report": {"about_report": None},
            "other issuer": {"issuer": 2},
            "report on another kind": {"kind": Kind.GENERAL},
            "manual on another kind": {"kind": Kind.GENERAL, "about_report": None, "manual_reference": "5", "manual_reference_on": on},
            "number alone": {"manual_reference": "5"},
            "date alone": {"manual_reference_on": on},
            "manual beside a letter": {"manual_reference": "5", "manual_reference_on": on, "refers_to": start},
        }.items():
            with self.subTest(name), self.assertRaises(DatabaseError), transaction.atomic():
                Entry.objects.bulk_create([self.copy_of(entry, **fields)])

    def test_sources_belong_to_the_engagement(self):
        entry = self.without_start()
        other = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
        for name, fields in {
            "report of another engagement": {"about_report": self.old_report(other)},
            "another report type": {"about_report": self.make_report(ReportState.ISSUED, report_type=ReportType.EXTERNAL_EVENT)},
            "report not issued": {"about_report": self.make_report(ReportState.APPROVED)},
            "engagement moved": {"engagement": other},
            "letter of another engagement": {"refers_to": self.system_letter(engagement=other)},
            "not a start letter": {"refers_to": self.create()},
        }.items():
            with self.subTest(name), self.assertRaises(ValidationError):
                changed = self.fresh(entry)
                for field, value in fields.items():
                    setattr(changed, field, value)
                changed.save()

    def test_bulk_update_never_writes_the_sources(self):
        entry = self.without_start()
        rows = Entry.objects.filter(pk=entry.pk)
        for values in ({"about_report": self.old_report()}, {"engagement": self.make_engagement(Division.CONTROL)}, {"refers_to": self.create()}):
            with self.subTest(values), self.assertRaises(ValidationError):
                rows.update(**values)

    def test_frozen_with_the_number(self):
        entry = self.without_start()
        self.update(entry, self.division_head, **MANUAL)
        entry = self.approved_end(entry)
        other = self.old_report(issued_at=timezone.now())
        for field, value in {"about_report": other, "manual_reference": "9", "manual_reference_on": today()}.items():
            with self.subTest(field), self.assertRaises(ValidationError):
                changed = self.fresh(entry)
                setattr(changed, field, value)
                changed.save()
            with self.subTest(field, by="update"), self.assertRaises(ValidationError):
                Entry.objects.filter(pk=entry.pk).update(**{field: value})
        with self.assertRaises(ValidationError):
            self.call("link_engagement", entry, None, actor=self.director)


class StructuralFieldTests(EndLetterTestCase):
    def assertBlocked(self, entry, reason):
        """لا يُقدَّم ولا يُعتمد، والسبب ظاهر، ولا زر."""
        with self.subTest(step="submit"):
            self.assertIn(reason, self.assertRefused(self.call, "submit", entry, actor=self.director).messages[0])
            page = self.page(self.director, entry)
            self.assertFalse(page.context["can"]["submit"])
            self.assertContains(page, reason)
        Entry.objects.filter(pk=entry.pk).update(status=Status.PENDING)
        with self.subTest(step="approve"):
            self.assertIn(reason, self.assertRefused(self.approve, entry).messages[0])
            self.assertFalse(self.page(self.director, entry).context["can"]["approve"])
        Entry.objects.filter(pk=entry.pk).update(status=Status.DRAFT)

    def test_start_reference_required_as_a_pair(self):
        entry = self.without_start()
        self.assertIn("ذي العدد ({عدد_كتاب_البدء}) بتاريخ ({تاريخ_كتاب_البدء})", entry.printed_body)  # فراغ ظاهر
        self.assertBlocked(entry, "{عدد_كتاب_البدء}")
        for half in MANUAL:
            with self.subTest(only=half):
                error = self.assertRefused(self.update, entry, self.division_head, **{half: MANUAL[half]})
                self.assertEqual(set(error.message_dict), set(MANUAL) - {half})
        self.update(entry, self.division_head, **MANUAL)
        self.assertIsNone(outgoing.submit_problem(self.fresh(entry), self.director))
        for field in START_FIELDS:
            with self.subTest(removed=field):
                body = self.fresh(entry).body
                self.update(entry, self.division_head, body=body.replace(f"{{{field}}}", "77"))
                self.assertBlocked(entry, f"{{{field}}}")
                self.update(entry, self.division_head, body=body)
        self.approved_end(entry)

    def test_report_number_cannot_be_altered_or_removed(self):
        _start, entry = self.with_start()
        body = entry.body
        for field in REPORT_FIELDS:
            for name, replacement in (("altered", "4/1/99"), ("removed", ""), ("escaped", f"{{{{{field}}}}}")):
                with self.subTest(field=field, change=name):
                    self.update(entry, self.division_head, body=body.replace(f"{{{field}}}", replacement))
                    self.assertBlocked(entry, f"{{{field}}}")
        self.update(entry, self.division_head, body=body)
        self.assertRefused(
            self.update, entry, self.division_head, **MANUAL
        )  # ولا يُدخل شيء يدوياً مكان ما في السجل

    def test_field_moved_to_the_subject_still_counts(self):
        _start, entry = self.with_start()
        self.update(entry, self.division_head, body=entry.body.replace("{عدد_التقرير}", ""), subject="انتهاء المهمة، التقرير {عدد_التقرير}")
        self.assertIsNone(outgoing.submit_problem(self.fresh(entry), self.director))

    def test_manual_reference_marked_and_reviewed(self):
        entry = self.without_start()
        self.update(entry, self.director, manual_reference="٧٧/س/2024", manual_reference_on=MANUAL["manual_reference_on"])
        entry = self.fresh(entry)
        self.assertEqual((entry.manual_reference, entry.refers_to), ("77/س/2024", None))
        self.assertNumbers(entry.printed_body, tuple(MANUAL.values()))
        event = self.events("outgoing_updated").latest("created_at")
        self.assertEqual(event.detail["changed_fields"], sorted(MANUAL))
        self.assertEqual(event.detail["changes"]["manual_reference"], ["", "77/س/2024"])
        self.assertEqual(self.participants(entry), {self.director})
        page = self.page(self.member_auditor, entry)
        self.assertContains(page, MANUAL_MARK)
        self.assertContains(page, '<bdi>77/س/2024</bdi>')
        english = "/en" + reverse("correspondence:entry_detail", args=[entry.pk])
        self.assertContains(self.as_user(self.member_auditor).get(english), "Manual reference")
        # في البصمة: التغيير بعد المراجعة يمسحها ويعيده إلى مسودة
        self.call("submit", entry, actor=self.director, reviewer=self.deputy)
        self.call("review", entry, actor=self.deputy)
        before = self.seen(entry)
        self.update(entry, self.division_head, manual_reference="78/س/2024")
        self.assertUnreviewedDraft(entry)
        self.assertNotEqual(self.seen(entry), before)
        self.assertRefused(self.call, "submit", entry, actor=self.division_head, reviewer=self.deputy, seen_fingerprint=before)
        self.call("submit", entry, actor=self.director, reviewer=self.deputy)
        self.call("review", entry, actor=self.deputy)
        approved = self.fresh(self.approve(entry, self.deputy) if self.deputy not in self.participants(entry) else entry)
        self.assertIn("(78/س/2024)", approved.body)
        self.assertContains(self.page(self.director, approved), MANUAL_MARK)

    def test_fingerprint_covers_the_manual_reference_itself(self):
        """ولو لم يُطبع منه شيء في النص."""
        entry = self.without_start()
        self.update(entry, self.division_head, body="نص بلا حقول.")
        before = self.seen(entry)
        self.update(entry, self.division_head, **MANUAL)
        self.assertNotEqual(self.seen(entry), before)

    def test_bad_manual_values_are_refused_on_their_field(self):
        entry = self.without_start()
        for name, fields, field in (
            ("card", {"manual_reference": TEST_CARD}, "manual_reference"),
            ("long", {"manual_reference": "9" * 101}, "manual_reference"),
            ("future", {"manual_reference_on": today() + timedelta(days=1)}, "manual_reference_on"),
        ):
            with self.subTest(name):
                self.assertIn(field, self.assertRefused(self.update, entry, self.division_head, **{**MANUAL, **fields}).message_dict)

    def test_values_are_printed_as_they_are(self):
        entry = self.without_start()
        self.update(entry, self.division_head, **{**MANUAL, "manual_reference": "{عدد_التقرير} <b>5</b>"})
        self.assertIn("({عدد_التقرير} <b>5</b>)", self.fresh(entry).printed_body)
        self.assertNotContains(self.page(self.director, entry), "<b>5</b>")
        self.assertIn("({عدد_التقرير} <b>5</b>)", self.approved_end(entry).body)

    def test_text_over_its_limit_names_no_single_field(self):
        """طال بعدد كتاب البدء لا بمرجع التكليف."""
        entry = self.without_start()
        self.update(entry, self.division_head, **{**MANUAL, "manual_reference": "س" * 90}, subject="س" * 450 + "{عدد_كتاب_البدء}")
        problem = outgoing.submit_problem(self.fresh(entry), self.director)
        self.assertIn("أطول من حده", problem)
        self.assertNotIn("مرجع التكليف", problem)

    def test_other_kinds_take_no_manual_reference(self):
        entry = self.draft()
        self.update(entry, self.division_head, **MANUAL)
        self.assertEqual(self.fresh(entry).manual_reference, "")

    def test_commission_reference_follows_the_engagement(self):
        start, entry = self.with_start()
        Engagement.objects.filter(pk=self.engagement.pk).update(commission_ref="مرجع {آخر}")
        self.assertIn("(مرجع {آخر})", self.fresh(entry).printed_body)
        self.assertNumbers(self.fresh(entry).printed_body, (start.reference, start.dated_on))
        self.assertIn("(مرجع {آخر})", self.approved_end(entry).body)

    def test_form(self):
        entry = self.without_start()
        form = LetterForm(user=self.division_head, entry=entry)
        self.assertLessEqual(set(MANUAL), set(form.fields))
        self.assertNotIn("issuer", form.fields)
        start = self.draft(engagement=self.engagement)
        self.assertNotIn("manual_reference", LetterForm(user=self.division_head, entry=start).fields)
        page = self.get(self.division_head, "letter_edit", entry.pk)
        for field in (*START_FIELDS, *REPORT_FIELDS):
            self.assertContains(page, f"{{{field}}}")
        self.assertContains(page, entry.about_report.official_reference)
        data = {**self.edit_data(entry), "manual_reference": "77", "manual_reference_on": "2026/01/05"}
        data.pop("issuer", None)
        half = self.as_user(self.division_head).post(reverse("correspondence:letter_edit", args=[entry.pk]), {**data, "manual_reference_on": ""})
        self.assertIn("manual_reference_on", half.context["form"].errors)
        response = self.as_user(self.division_head).post(reverse("correspondence:letter_edit", args=[entry.pk]), data, follow=True)
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertEqual(self.fresh(entry).manual_reference, "77")
        self.approve(self.submitted(start, self.director))
        self.assertFalse(set(MANUAL) & set(LetterForm(user=self.division_head, entry=self.fresh(entry)).fields))


class StartLetterTests(EndLetterTestCase):
    """كتاب البدء يُعتمد أو يُلغى أو يُحجب وكتاب الانتهاء قائم."""

    def assertPendingAdvice(self, entry, reason):
        """لا زر في صفحة كتاب معلّق: يُقال إنه يعود إلى مسودة أولاً، للمعتمد ولمن يعدّل المرجع اليدوي سواء."""
        page = self.page(self.director, entry)
        self.assertFalse(page.context["can"]["refill"])
        refused = self.assertRefused(self.approve, entry).messages[0]
        self.assertEqual(page.context["approval_problem"], refused)
        for message in (refused, self.assertRefused(self.update, entry, self.division_head, manual_reference="79").messages[0]):
            self.assertIn(reason, message)
            self.assertIn("إلى مسودة", message)
            self.assertNotIn(REFILL, message)

    def test_refill_button_is_named_only_where_it_shows(self):
        """من حُجب عنه قيد التقرير لا زر له، ورسالته رسالة من تعذّر ملء كتابه لعلّة في القالب، فلا يُستدل بها على محجوب."""
        head = self.second_head()
        for name in ("other start", "lost start", "removed field"):
            with self.subTest(name):
                engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                if name == "other start":
                    start = self.draft(engagement=engagement)
                    entry = self.without_start(engagement)
                    self.approve(self.submitted(start, self.director))
                else:
                    start, entry = self.with_start(engagement)
                    if name == "lost start":
                        self.call("cancel", start, "لم يخرج", actor=self.director)
                body = "نص بلا حقول." if name == "removed field" else entry.body
                self.update(entry, head, subject="انتهاء المهمة", body=body)

                def shown():
                    page = self.page(head, entry)
                    problem = page.context["submit_problem"]
                    self.assertEqual(page.context["can"]["refill"], f"اضغط «{REFILL}" in problem)
                    return page.context["can"]["refill"], problem

                self.assertTrue(shown()[0])
                with mock.patch.object(outgoing, "_fill_from_template", side_effect=ValidationError("علّة في القالب")):
                    broken = shown()
                Entry.objects.filter(report=entry.about_report).update(classification=TOP)
                self.assertEqual(shown(), broken)
                self.assertFalse(broken[0])
                self.assertNotIn(REFILL, broken[1])

    def edit_with_manual(self, entry, change, user=None, prefix="", **typed):
        """تُفتح صفحة التعديل، ثم يقع `change`، ثم تُرسل الصفحة كما كانت ومعها `typed`."""
        client, url = self.as_user(user or self.division_head), prefix + reverse("correspondence:letter_edit", args=[entry.pk])
        form = client.get(url).context["form"]
        self.assertLessEqual(set(MANUAL), set(form.fields))
        data = {name: "" if form[name].value() is None else form[name].value() for name in form.fields}
        if data["manual_reference_on"]:
            data["manual_reference_on"] = f"{data['manual_reference_on']:%Y/%m/%d}"
        change()
        data |= typed
        return client.post(url, data), {name: value for name, value in data.items() if name not in MANUAL}, url

    def test_typed_manual_reference_is_never_dropped_silently(self):
        """اعتُمد كتاب البدء والصفحة مفتوحة، فزال الحقلان من النموذج: يُرفض الحفظ ويُذكر ما كُتب، ثم يُحفظ النص بلا مرجع."""
        typed = {"manual_reference": "77/س/2024", "manual_reference_on": "2026/01/05", "subject": "موضوع كتبته"}
        for prefix, reason in (("", "كتاب بدء معتمد في السجل"), ("/en", "has an approved start letter")):
            with self.subTest(prefix=prefix):
                engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                start = self.draft(engagement=engagement)
                entry = self.without_start(engagement)
                before = self.seen(entry)
                response, rest, url = self.edit_with_manual(
                    entry, lambda: self.approve(self.submitted(start, self.director)), prefix=prefix, **typed
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, reason)
                for value in typed.values():
                    self.assertContains(response, value)
                self.assertEqual((self.seen(entry), self.fresh(entry).manual_reference), (before, ""))
                self.assertFalse(self.participants(entry))
                again = self.as_user(self.division_head).post(url, rest)
                self.assertRedirects(again, prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
                self.assertEqual((self.fresh(entry).subject, self.fresh(entry).manual_reference), ("موضوع كتبته", ""))

    def test_manual_reference_after_another_refilled(self):
        """أعاد غيره الملء والصفحة مفتوحة: المرجع المكتوب يُذكر، ولا يُطلب ملء تم."""
        start = self.draft()
        entry = self.without_start(self.engagement)

        def refilled():
            self.approve(self.submitted(start, self.director))
            self.refill(entry, self.director)

        response, _rest, _url = self.edit_with_manual(entry, refilled, manual_reference="77", manual_reference_on="2026/01/05")
        self.assertContains(response, "كتاب بدء معتمد في السجل")
        self.assertContains(response, "2026/01/05")
        self.assertNotIn(REFILL, str(response.context["form"].non_field_errors()))
        self.assertNotIn(NEEDS_REFILL, str(response.context["form"].non_field_errors()))

    def test_untouched_manual_reference_does_not_stop_the_text(self):
        """المرجع المحفوظ من قبل لم يتغير، فلا شيء يسقط: تعديل النص وحده يُحفظ."""
        start = self.draft()
        entry = self.without_start(self.engagement)
        self.update(entry, self.division_head, **MANUAL)
        response, _rest, _url = self.edit_with_manual(
            entry, lambda: self.approve(self.submitted(start, self.director)), subject="موضوع كتبته"
        )
        self.assertEqual(response.status_code, 302)
        entry = self.fresh(entry)
        self.assertEqual((entry.subject, entry.manual_reference), ("موضوع كتبته", MANUAL["manual_reference"]))

    def test_hidden_start_letter_gives_the_general_refusal_on_the_page(self):
        """قبل الملء وبعده: الرفض العام وحده، بلا ذكر كتاب البدء."""
        head = self.second_head()
        for refills in (False, True):
            with self.subTest(refills=refills):
                engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                start = self.draft(engagement=engagement)
                entry = self.without_start(engagement)
                self.update(entry, head, subject="انتهاء المهمة")  # مشارك، فيبقى يراه

                def hidden(start=start, entry=entry, refills=refills):
                    self.approve(self.submitted(start, self.director))
                    self.call("reclassify", start, TOP, "limited_distribution", actor=self.director)
                    if refills:
                        self.refill(entry, self.director)

                response, _rest, _url = self.edit_with_manual(
                    entry, hidden, user=head, manual_reference="77", manual_reference_on="2026/01/05"
                )
                self.assertEqual(response.context["form"].non_field_errors()[0], REFUSAL)
                self.assertNotContains(response, "كتاب بدء معتمد في السجل")
                self.assertNotIn(self.fresh(start).reference, str(response.context["form"].non_field_errors()))
                self.assertContains(response, "2026/01/05")
                self.assertEqual(self.fresh(entry).manual_reference, "")

    def test_edit_page_says_where_the_start_number_comes_from(self):
        """اليدوي لا يُوصف بأنه من سجل البريد، وعدد التقرير يبقى منه."""
        start = self.draft()
        entry = self.without_start(self.engagement)

        def sources():
            page = self.get(self.division_head, "letter_edit", entry.pk).content.decode()
            return page.count("يُملأ من سجل البريد"), page.count("يُملأ من «كتاب بدء خارج النظام» أدناه"), page.count("متى أُعيد ملء الكتاب")

        self.assertEqual(sources(), (2, 2, 0))
        self.update(entry, self.division_head, **MANUAL)
        self.assertEqual(sources(), (2, 2, 0))
        self.approve(self.submitted(start, self.director))
        self.assertEqual(sources(), (2, 0, 2))
        self.refill(entry, self.division_head)
        self.assertEqual(sources(), (4, 0, 0))

    def test_start_draft_allows_manual_reference_until_approved(self):
        start = self.draft()
        entry = self.without_start(self.engagement)
        self.assertIsNone(entry.refers_to)
        self.update(entry, self.division_head, **MANUAL)
        self.assertIsNone(outgoing.submit_problem(self.fresh(entry), self.director))
        start = self.approve(self.submitted(start, self.director))
        for name, action in {
            "manual": lambda: self.update(entry, self.division_head, manual_reference="78"),
            "submit": lambda: self.call("submit", entry, actor=self.division_head),
        }.items():
            with self.subTest(name):
                self.assertIn(REFILL, self.assertRefused(action).messages[0])
        Entry.objects.filter(pk=entry.pk).update(status=Status.PENDING)
        self.assertPendingAdvice(entry, "كتاب بدء معتمد في السجل")
        Entry.objects.filter(pk=entry.pk).update(status=Status.DRAFT)
        # تعديل النص وحده يبقى جائزاً
        self.update(entry, self.division_head, subject="انتهاء المهمة")
        self.assertTrue(self.page(self.division_head, entry).context["can"]["refill"])
        self.refill(entry, self.division_head)
        entry = self.fresh(entry)
        self.assertEqual((entry.refers_to, entry.manual_reference, entry.manual_reference_on), (start, "", None))
        self.assertNumbers(entry.printed_body, (start.reference, start.dated_on))
        self.approved_end(entry)

    def test_same_printed_manual_reference_still_needs_refill(self):
        """مرجع يدوي يطابق عدد كتاب البدء حرفاً: النص لا يتغير، والمصدر يتغير."""
        start, entry = self.draft(), self.without_start(self.engagement)
        self.update(entry, self.division_head, manual_reference="4/1/41", manual_reference_on=today())
        start = self.approve(self.submitted(start, self.director))
        self.assertEqual(start.reference, "4/1/41")
        self.assertRefused(self.call, "submit", entry, actor=self.division_head)
        self.refill(entry, self.division_head)
        self.assertEqual(self.fresh(entry).refers_to, start)

    def test_cancelled_start_letter_blocks(self):
        start, entry = self.with_start()
        self.call("cancel", start, "لم يخرج", actor=self.director)
        self.assertRefused(self.call, "submit", entry, actor=self.director)
        page = self.page(self.director, entry)
        self.assertFalse(page.context["can"]["submit"])
        self.assertIn("لم يعد ساري العدد", page.context["submit_problem"])
        Entry.objects.filter(pk=entry.pk).update(status=Status.PENDING)
        self.assertPendingAdvice(entry, "لم يعد ساري العدد")
        Entry.objects.filter(pk=entry.pk).update(status=Status.DRAFT)
        refused = self.assertRefused(self.update, entry, self.division_head, **MANUAL)
        self.assertIn("لم يعد ساري العدد", refused.messages[0])
        self.refill(entry, self.division_head)
        entry = self.fresh(entry)
        self.assertIsNone(entry.refers_to)
        self.assertIn("({عدد_كتاب_البدء})", entry.printed_body)
        self.update(entry, self.division_head, **MANUAL)
        self.approved_end(entry)

    def test_replacement_start_letter_needs_refill(self):
        start, entry = self.with_start()
        self.call("cancel", start, "لم يخرج", actor=self.director)
        second = self.approved_start(self.engagement)
        self.assertIn(REFILL, self.assertRefused(self.call, "submit", entry, actor=self.director).messages[0])
        self.refill(entry, self.division_head)
        self.assertEqual(self.fresh(entry).refers_to, second)

    def test_numbered_letter_keeps_its_start_letter_from_cancellation(self):
        start, entry = self.with_start()
        entry = self.approved_end(entry)
        self.assertIn(entry.reference, self.assertRefused(self.call, "cancel", start, "سبب", actor=self.director).messages[0])
        self.call("cancel", entry, "سبب", actor=self.director)
        self.call("cancel", start, "سبب", actor=self.director)

    def test_hidden_start_letter_takes_the_general_refusal(self):
        start = self.draft()
        entry = self.without_start(self.engagement)
        self.update(entry, self.division_head, **MANUAL)
        start = self.approve(self.submitted(start, self.director))
        self.call("reclassify", start, TOP, "limited_distribution", actor=self.director)
        self.assertGenericRefusal(self.update, entry, self.division_head, manual_reference="78")
        self.assertGenericRefusal(self.call, "submit", entry, actor=self.division_head)
        self.assertGenericRefusal(self.refill, entry, self.division_head)
        page = self.page(self.division_head, entry)
        self.assertFalse(page.context["can"]["refill"] or page.context["can"]["submit"])
        self.assertEqual(page.context["submit_problem"], REFUSAL)
        self.assertNotContains(page, start.reference)
        self.assertIn(REFILL, outgoing.submit_problem(self.fresh(entry), self.director))

    def test_refill_takes_the_level_of_the_new_source(self):
        start = self.draft()
        entry = self.without_start(self.engagement)
        start = self.approve(self.submitted(start, self.director))
        self.call("reclassify", start, TOP, "limited_distribution", actor=self.director)
        self.assertEqual(self.level(entry)[0], "secret")  # لا يشير إليه بعد
        self.refill(entry, self.director)
        self.assertEqual(self.level(entry)[0], TOP)
        detail = self.events("entry_reclassified").latest("created_at").detail
        self.assertEqual((detail["new_classification"], detail["follows_start_letter"]), (TOP, True))

    def test_refill_restores_removed_fields_and_keeps_the_manual_reference(self):
        entry = self.without_start()
        self.update(entry, self.division_head, body="نص بلا حقول.", **MANUAL)
        self.refill(entry, self.division_head)
        entry = self.fresh(entry)
        self.assertEqual(entry.manual_reference, MANUAL["manual_reference"])
        self.assertNumbers(entry.printed_body, tuple(MANUAL.values()))
        self.assertRefused(self.refill, entry, self.division_head)
        self.assertRefused(self.refill, entry, self.division_head, seen="x")


class LevelTests(EndLetterTestCase):
    def test_classification_follows_stricter_source(self):
        """الأشد من كتاب البدء وقيد التقرير، في كل من التصنيف والتداول."""
        start = self.approved_start(self.started())
        self.call("reclassify", start, "restricted", "limited_distribution", actor=self.director)
        report = self.results()
        self.assertEqual(self.level(self.end()), ("secret", "limited_distribution"))
        self.call("delete_draft", self.end(), actor=self.director)
        self.call("reclassify", self.entry_of(report), "public", "public", actor=self.director)
        self.assertEqual(self.level(self.create_end(report)), ("restricted", "limited_distribution"))

    def test_raising_each_source(self):
        """رفع أي منهما يرفعه، مسودةً ومعتمداً، فيزول أثره من التبويب والنقص والتنبيه وكشف السجل."""
        for source in ("start", "report"):
            for approved in (False, True):
                with self.subTest(source=source, approved=approved):
                    engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                    start, entry = self.with_start(engagement)
                    if approved:
                        self.approved_end(entry)
                    Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.COMPLETED)
                    raised = start if source == "start" else self.entry_of(entry.about_report)
                    self.assertIn(entry, self.tab(self.division_head, engagement).context["letters"].rows)
                    self.assertEqual("end" in self.gap_kinds(self.division_head, engagement), not approved)
                    self.assertEqual(self.notice(self.division_head, engagement), not approved)
                    self.assertEqual(self.in_register(self.division_head, entry), approved)
                    self.call("reclassify", raised, TOP, "limited_distribution", actor=self.director)
                    self.assertEqual(self.level(entry)[0], TOP)
                    detail = self.events("entry_reclassified").filter(object_id=str(entry.pk)).get().detail
                    self.assertTrue(detail["follows_start_letter" if source == "start" else "follows_report"])
                    self.assertNotIn(entry, self.tab(self.division_head, engagement).context["letters"].rows)
                    self.assertEqual(self.gap_kinds(self.division_head, engagement), [])
                    self.assertFalse(self.notice(self.division_head, engagement))
                    self.assertFalse(self.in_register(self.division_head, entry))
                    self.assertEqual(self.in_register(self.director, entry), approved)
                    self.assertEqual("end" in self.gap_kinds(self.director, engagement), not approved)

    def in_register(self, user, entry):
        """أهو في كشف السجل PDF الذي يولّده المستخدم اليوم؟ ولا مسودة فيه."""
        with mock.patch(HTML_TO_PDF, side_effect=lambda html: html.encode()):
            html, _count = render_register_pdf(User.objects.get(pk=user.pk), direction=BOTH, date_from=today(), date_to=today())
        return self.fresh(entry).number is not None and self.fresh(entry).reference in [row[0] for row in cells(html.decode())]

    def notice(self, user, engagement=None):
        url = reverse("engagements:engagement_detail", args=[(engagement or self.engagement).pk])
        return WITHOUT_LETTER in self.as_user(user).get(url).content.decode()

    def test_circulation_follows_too_and_lowering_leaves_it(self):
        start, entry = self.with_start()
        for row in (start, self.entry_of(entry.about_report), entry):
            if row != entry:
                self.call("reclassify", row, "public", "public", actor=self.director)
        self.assertEqual(self.level(entry), ("secret", "limited_distribution"))
        self.call("reclassify", entry, "public", "public", actor=self.director)
        self.call("reclassify", self.entry_of(entry.about_report), "public", "internal", actor=self.director)
        self.assertEqual(self.level(entry), ("public", "internal"))

    def test_never_below_either_source(self):
        start, entry = self.with_start()
        report_entry = self.entry_of(entry.about_report)
        for low, high in ((start, report_entry), (report_entry, start)):
            with self.subTest(high=high.kind):
                self.call("reclassify", high, "secret", "limited_distribution", actor=self.director)
                self.call("reclassify", low, "public", "public", actor=self.director)
                self.assertRefused(self.call, "reclassify", entry, "public", "limited_distribution", actor=self.director)
                self.assertRefused(self.call, "reclassify", entry, "secret", "public", actor=self.director)
                form = ReclassifyForm(entry=self.fresh(entry), can_lower=True)
                self.assertEqual([value for value, _label in form.fields["classification"].choices], ["secret", "top_secret"])
                self.assertEqual([value for value, _label in form.fields["circulation_scope"].choices], ["limited_distribution"])

    def test_raising_an_incoming_reaches_it_through_the_start_letter(self):
        """وارد صار «سري للغاية» يرفع كتاب البدء الذي يرد عليه، ومعه ما يشير إليه."""
        received = self.incoming()
        start = self.draft()
        outgoing.set_reply(start.pk, received.pk, True, seen_reply=outgoing.reply_token(start), actor=self.director, ip=IP)
        self.approve(self.submitted(start, self.director))
        self.results()
        entry = self.end()
        self.call("reclassify", received, TOP, "limited_distribution", actor=self.director)
        self.assertEqual((self.level(start)[0], self.level(entry)[0]), (TOP, TOP))

    def test_preparer_keeps_the_letter_without_its_sources(self):
        """من شارك في إعداده يبقى يراه بعد الرفع، بلا رابط مصدريه؛ وغيره يفقده (قرار 8)."""
        head = self.second_head()
        start, entry = self.with_start()
        self.update(entry, head, subject="انتهاء المهمة")
        report_entry = self.entry_of(entry.about_report)
        page = self.page(head, entry)
        for source in (start, report_entry):
            self.assertContains(page, reverse("correspondence:entry_detail", args=[source.pk]))
            self.call("reclassify", source, TOP, "limited_distribution", actor=self.director)
        page = self.page(head, entry)
        for source in (start, report_entry):
            self.assertNotContains(page, reverse("correspondence:entry_detail", args=[source.pk]))
            self.assertNotIn(source, page.context["linked"])
        self.assertGenericRefusal(self.refill, entry, head)
        self.assertEqual(self.get(self.division_head, "entry_detail", entry.pk).status_code, 404)


class GapTests(EndLetterTestCase):
    def assertNoTrace(self, user, engagement=None):
        engagement = engagement or self.engagement
        self.assertNotIn("end", self.gap_kinds(user, engagement))
        self.assertGenericRefusal(self.request, user, engagement, kind="end")
        self.assertNotIn(CREATE_END, self.tab_html(user, engagement))
        self.assertNotContains(self.tab(user, engagement), WITHOUT_LETTER)

    def test_hidden_start_letter_or_entry_gives_no_draft_and_no_gap(self):
        head = self.second_head()
        for source in ("start", "report"):
            with self.subTest(source):
                engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                start, entry = self.with_start(engagement)
                Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.COMPLETED)
                self.call("delete_draft", entry, actor=self.director)
                self.assertIn("end", self.gap_kinds(head, engagement))
                hidden = start if source == "start" else self.entry_of(entry.about_report)
                Entry.objects.filter(pk=hidden.pk).update(classification=TOP)
                self.assertNoTrace(head, engagement)
                self.assertIsNone(self.create_end(entry.about_report, head))
                self.assertIn("end", self.gap_kinds(self.director, engagement))
                self.assertIn(CREATE_END, self.tab_html(self.director, engagement))
                self.assertIsNotNone(self.create_end(entry.about_report))

    def test_unnumbered_hidden_start_letter_is_no_obstacle_and_no_trace(self):
        start = self.draft()
        self.call("reclassify", start, TOP, "limited_distribution", actor=self.director)
        entry = self.without_start(self.engagement)
        self.call("delete_draft", entry, actor=self.director)
        self.assertIsNone(self.request(self.division_head, kind="end").refers_to)

    def test_who_may_not_read_reports_has_no_gap(self):
        self.results(self.started())
        self.call("delete_draft", self.end(), actor=self.director)
        self.assertIn("end", self.gap_kinds(self.division_head))
        self.deny(self.division_head, "reports.view_all")
        self.assertNoTrace(self.division_head)

    def deny(self, user, code):
        from apps.accounts.models import RolePermission

        RolePermission.objects.filter(role=user.role, permission__code=code).delete()

    def test_gap_with_corrected_report(self):
        report = self.results(self.started())
        self.call("delete_draft", self.end(), actor=self.director)
        self.corrected(report)
        self.assertEqual(self.gap_kinds(self.director), ["start", "end"])
        entry = self.request(self.director, kind="end")
        self.assertEqual(entry.about_report, report)
        self.assertEqual(self.gap_kinds(self.director), ["start", "end"])  # مسودته قائمة
        self.update(entry, self.division_head, **MANUAL)
        self.approved_end(entry)
        self.assertEqual(self.gap_kinds(self.director), ["start"])
        self.old_report(issued_at=timezone.now())
        self.assertEqual(self.gap_kinds(self.director), ["start"])  # بند واحد للمهمة ولو تعددت تقاريرها

    def test_not_missing_before_a_report_is_issued(self):
        self.make_report(ReportState.APPROVED, engagement=self.started())
        self.make_report(ReportState.ISSUED, report_type=ReportType.EXTERNAL_EVENT)
        self.assertEqual(self.gap_kinds(self.director), ["start"])

    def test_dismissed_gap_refuses_the_letter(self):
        report = self.results(self.started())
        self.assertRefused(gaps.dismiss_gap, self.engagement.pk, "end", "سبب", actor=self.director, ip=IP)
        self.call("delete_draft", self.end(), actor=self.director)
        gaps.dismiss_gap(self.engagement.pk, "end", "أُبلغت الجهة بكتاب ورقي", actor=self.director, ip=IP)
        self.assertEqual(self.gap_kinds(self.director), ["start"])
        self.assertIsNone(self.create_end(report))
        self.assertGenericRefusal(self.request, self.director, kind="end")
        self.assertEqual(GapDismissal.objects.get().get_kind_display(), str(GapKind.END.label))

    def test_buttons_are_what_the_server_accepts(self):
        """زر كتاب الانتهاء: الظاهر مقبول والمخفي مرفوض، لكل دور وفي كل حال."""
        def fresh():
            made = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
            self.add_member(made, self.member_auditor)
            return made

        states = {"no report": fresh(), "drafted": fresh(), "missing": fresh(), "missing with start": fresh(), "approved": fresh()}
        self.without_start(states["drafted"])
        self.call("delete_draft", self.without_start(states["missing"]), actor=self.director)
        self.call("delete_draft", self.with_start(states["missing with start"])[1], actor=self.director)
        self.approved_end(self.with_start(states["approved"])[1])
        offered = set()
        for state, engagement in states.items():
            for user in User.objects.exclude(role__code="auditee"):
                url = self.request_url(engagement, "end")
                page = reverse("engagements:engagement_detail", args=[engagement.pk]) + "?tab=letters"
                shown = f'action="{url}"' in self.as_user(user).get(page).content.decode()
                with self.subTest(state=state, user=user.username), transaction.atomic():
                    before = Entry.objects.count()
                    self.as_user(user).post(url)
                    self.assertEqual(shown, Entry.objects.count() > before)
                    transaction.set_rollback(True)
                if shown:
                    offered.add((state, user.username))
        self.assertEqual({state for state, _user in offered}, {"missing", "missing with start"})
        self.assertIn(("missing", "member_auditor"), offered)

    def test_completed_without_letter_notice(self):
        report = self.results(self.started())
        entry = self.end()
        url = reverse("engagements:engagement_detail", args=[self.engagement.pk])
        self.assertNotContains(self.as_user(self.director).get(url), WITHOUT_LETTER)
        Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.COMPLETED)
        for prefix, text in (("", WITHOUT_LETTER), ("/en", "completed, but its end letter has not been approved")):
            page = self.as_user(self.director).get(prefix + url)
            self.assertContains(page, text)
            self.assertContains(page, prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertNotContains(self.as_user(self.viewer).get(url), WITHOUT_LETTER)
        self.assertNotContains(self.as_user(self.other_auditor).get(url), WITHOUT_LETTER)
        self.call("delete_draft", entry, actor=self.director)
        self.assertContains(self.as_user(self.director).get(url), WITHOUT_LETTER)
        self.assertNotContains(self.as_user(self.other_auditor).get(url), WITHOUT_LETTER)
        entry = self.create_end(report)
        self.update(entry, self.division_head, **MANUAL)
        self.approved_end(entry)
        self.assertNotContains(self.as_user(self.director).get(url), WITHOUT_LETTER)

    def test_gap_page(self):
        self.results(self.started())
        self.call("delete_draft", self.end(), actor=self.director)
        page = self.get(self.division_head, "gap_list")
        self.assertContains(page, "كتاب انتهاء المهمة")
        self.assertContains(page, self.request_url(kind="end"))


class MigrationTests(test_correspondence_gaps.UpgradedTestCase):
    """0010 على قاعدة فيها مهام وتقارير سبقته، ورجوعه."""

    def setUp(self):
        self.addCleanup(self.migrate)
        super().setUp()

    def migrate(self, name=None):
        executor = MigrationExecutor(connection)
        executor.migrate([("correspondence", name)] if name else executor.loader.graph.leaf_nodes())

    def report(self, engagement):
        report = PeriodicReport(
            report_type=ReportType.ENGAGEMENT_RESULTS, engagement=engagement, period_year=2026, created_by=self.director,
            report_number=PeriodicReport.objects.count() + 1, state=ReportState.ISSUED, issued_at=timezone.now(), **REPORT_DETAILS,
        )
        return PeriodicReport.objects.bulk_create([report])[0]

    def ends(self):
        return {pk for pk, kind in self.found() if kind == "end"}

    def dismissed(self):
        return set(GapDismissal.objects.filter(kind="end").values_list("engagement_id", "by"))

    def test_upgrade_excludes_completed_and_cancelled(self):
        self.migrate("0009_commissions")
        rows = {status: self.engagement(status) for status in ("planned", "in_progress", "reporting", "completed", "cancelled")}
        for engagement in rows.values():
            self.report(engagement)
        self.migrate()
        self.assertEqual(self.dismissed(), {(rows["completed"].pk, None), (rows["cancelled"].pk, None)})
        self.assertEqual(self.ends(), {rows[status].pk for status in ("planned", "in_progress", "reporting")})
        self.assertIsNone(engagement_letters.create_end_draft(rows["completed"].reports.get().pk, actor=self.director, ip=IP))
        # ما اكتمل بعد الترقية يبقى ناقصاً
        self.move(rows["reporting"], "completed")
        self.assertIn(rows["reporting"].pk, self.ends())

    def test_goes_back_and_forth_before_use(self):
        self.migrate("0009_commissions")
        completed = self.engagement("completed")
        for _round in range(2):
            self.migrate()
            self.assertEqual(self.dismissed(), {(completed.pk, None)})
            self.migrate("0009_commissions")
            self.assertFalse(GapDismissal.objects.filter(kind="end").exists())
        if connection.vendor == "postgresql":  # المحفِّز عاد بعد إزالة الاستثناءات، ودالتا 0009 كما كانتا
            GapDismissal.objects.create(engagement=completed, kind="start", reason="سبب", by=self.director)
            with self.assertRaisesRegex(DatabaseError, "append-only"), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("DELETE FROM correspondence_gapdismissal")
            with connection.cursor() as cursor:
                cursor.execute("SELECT prosrc FROM pg_proc WHERE proname IN ('correspondence_entry_numbered', 'correspondence_entry_relations')")
                sources = [source for (source,) in cursor.fetchall()]
            self.assertEqual(len(sources), 2)
            previous = migration.commissions.ENTRY_FUNCTION_SQL, migration.commissions.RELATION_FUNCTION_SQL
            for source in sources:
                self.assertTrue(any(source.strip() in sql for sql in previous))

    def test_refused_after_use_before_changing_anything(self):
        """كتاب ولو حُذف، أو بند أغلقه مستخدم: لا يُسقط عمود ولا استثناء."""
        self.migrate("0009_commissions")
        completed = self.engagement("completed")
        self.migrate()
        report = self.report(self.engagement("in_progress"))
        letter = engagement_letters.create_end_draft(report.pk, actor=self.director, ip=IP)
        outgoing.delete_draft(letter.pk, actor=self.director, ip=IP)
        self.assertRefused({(completed.pk, None)})
        seed_letter_templates()

    def test_refused_after_a_dismissal(self):
        report = self.report(self.engagement("in_progress"))
        gaps.dismiss_gap(report.engagement_id, "end", "سبب", actor=self.director, ip=IP)
        self.assertRefused({(report.engagement_id, self.director.pk)})

    def assertRefused(self, dismissed):
        with self.assertRaisesRegex(RuntimeError, "correspondence/0010"):
            self.migrate("0009_commissions")
        self.assertEqual(self.dismissed(), dismissed)
        self.assertIn(("correspondence", "0010_end_letters"), MigrationExecutor(connection).loader.applied_migrations)


Races = test_correspondence_reports.ConcurrencyTests


@on_postgres
class EndConcurrencyTests(TransactionTestCase):
    """باتصالين: كتاب واحد لإصدارين معاً، واعتماد الانتهاء مع إلغاء كتاب البدء ومع إعادة تصنيفه، بالترتيبين."""

    setUp, make_engagement, report, issuing = Races.setUp, Races.make_engagement, Races.report, Races.issuing
    in_order = test_correspondence_postgres.ConcurrencyTests.in_order

    def approving(self, entry, **fields):
        outgoing.submit(entry.pk, actor=self.director, ip=IP, **seen_now(entry))
        seen = seen_now(entry)

        def approve():
            with mock.patch(RENDER, return_value=PDF):
                outgoing.approve(entry.pk, actor=self.director, ip=IP, **seen)

        return approve

    def letters(self):
        """(كتاب البدء المعتمد، اعتماد كتاب الانتهاء المقدَّم) لمهمة جديدة."""
        seed_letter_templates()
        Engagement.objects.update(is_deleted=True)
        sequence = Engagement.objects.count() + 1
        self.engagement = Engagement(**{
            field.attname: getattr(self.engagement, field.attname) for field in Engagement._meta.concrete_fields if field.name != "id"
        } | {
            "sequence": sequence, "engagement_number": f"{sequence}-4-2026", "is_deleted": False,
            "status": "in_progress", "started_at": timezone.now(),
        })
        Engagement.objects.bulk_create([self.engagement])
        start = engagement_letters.create_start_draft(self.engagement.pk, actor=self.director, ip=IP)
        self.approving(start)()
        self.issuing(self.report(PeriodicReport.objects.count() + 1))()
        return start, Entry.objects.get(kind=Kind.END, engagement=self.engagement)

    def test_two_first_reports_make_one_letter(self):
        seed_letter_templates()
        reports = [self.report(1), self.report(2)]
        with mock.patch("apps.reports.views.create_end_draft", return_value=None):
            for report in reports:
                self.issuing(report)()
        made = []

        def create(report):
            return lambda: made.append(engagement_letters.create_end_draft(report.pk, actor=self.director, ip=IP))

        self.assertEqual(self.in_order(*map(create, reports)), ["ok", "ok"])
        self.assertEqual(made, [Entry.objects.get(kind=Kind.END), None])
        self.assertEqual(made[0].about_report, min(reports, key=lambda report: report.pk))  # الساعة ثابتة، فالمعرّف يرتّبهما

    def test_approval_against_cancelling_the_start_letter(self):
        for approve_first in (True, False):
            start, entry = self.letters()
            actions = [self.approving(entry), lambda: outgoing.cancel(start.pk, "لم يخرج", actor=self.deputy, ip=IP)]
            with self.subTest(approve_first=approve_first):
                self.assertEqual(self.in_order(*(actions if approve_first else reversed(actions))), ["ok", "refused"])
                start.refresh_from_db()
                entry.refresh_from_db()
                self.assertEqual((start.status, entry.status), ("approved", "approved") if approve_first else ("cancelled", "pending"))

    def test_approval_against_raising_the_start_letter(self):
        for approve_first in (True, False):
            start, entry = self.letters()
            raising = lambda: entries.reclassify(start.pk, TOP, "limited_distribution", actor=self.deputy, ip=IP)  # noqa: E731
            actions = [self.approving(entry), raising]
            with self.subTest(approve_first=approve_first):
                self.assertEqual(self.in_order(*(actions if approve_first else reversed(actions))), ["ok", "ok"])
                entry.refresh_from_db()
                self.assertEqual((entry.status, entry.classification), ("approved", TOP))
