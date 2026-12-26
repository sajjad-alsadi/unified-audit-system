"""الأرشيف السنوي لسجل البريد (docs/specs/correspondence.md §4.1 و§8.2، والمعياران 22 و23).

الساعة ثابتة في كل اختبار: لا يعتمد شيء هنا على تاريخ التشغيل.
"""
import re
from datetime import UTC, date, datetime
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.http import Http404
from django.test import skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import UserSession
from apps.auditlog.models import AuditEvent
from apps.correspondence import files, incoming, outgoing
from apps.correspondence.access import can_edit_record, visible_entries
from apps.correspondence.models import (
    Circulation,
    Classification,
    Direction,
    Entry,
    EntryFile,
    FileRole,
    Status,
)
from apps.correspondence.numbering import set_opening_number
from tests.base import assert_rows_locked_before_first_event, enable_mfa
from tests.test_correspondence_files import note
from tests.test_correspondence_incoming import IncomingTestCase
from tests.test_correspondence_outgoing import IP, OutgoingTestCase, other_pdf
from tests.test_correspondence_views import PageMixin

DECEMBER = datetime(2026, 12, 20, 8, tzinfo=UTC)
LAST_MINUTE = datetime(2026, 12, 31, 20, 59, tzinfo=UTC)  # 23:59 بتوقيت بغداد
MIDNIGHT = datetime(2026, 12, 31, 21, tzinfo=UTC)  # 00:00 من 2027/01/01
JANUARY = datetime(2027, 1, 10, 8, tzinfo=UTC)
ARCHIVED = "للقراءة فقط"


class ArchiveTestCase(PageMixin, OutgoingTestCase):
    """سجلان افتُتحا في كانون الأول 2026: الصادر عند 39 والوارد عند 17."""

    data, register = IncomingTestCase.data, IncomingTestCase.register

    def setUp(self):
        patcher = mock.patch("django.utils.timezone.now", return_value=DECEMBER)
        self.clock = patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        set_opening_number(Direction.INCOMING, 17, actor=self.director, ip=IP)
        self.registrar = self.other_auditor

    def at(self, moment):
        self.clock.return_value = moment

    def on_incoming(self, name, target, *args, actor=None, **kwargs):
        return getattr(incoming, name)(target.pk, *args, actor=actor or self.director, ip=IP, **kwargs)

    def issued(self, **fields):
        entry = self.approved(**fields)
        self.sign(entry, self.director)
        return self.fresh(entry)

    def closed(self, **fields):
        return self.on_incoming("close_incoming", self.register(**fields), "للحفظ والعلم")

    def cancelled(self, **fields):
        return self.call("cancel", self.approved(**fields), "لم يخرج", actor=self.director)

    def reopen(self, entry, reason="ورد ملحق", actor=None):
        return self.call("reopen", entry, reason, actor=actor or self.director)

    def rearchive(self, entry, actor=None):
        return self.call("rearchive", entry, actor=actor or self.director)

    def one_of_each(self):
        """قيد في كل حالة، بتاريخ الساعة الآن؛ الاسم ← القيد."""
        return {
            "registered": self.register(),
            "closed": self.closed(),
            "draft": self.create(),
            "pending": self.pending(),
            "approved": self.approved(),
            "issued": self.issued(),
            "cancelled": self.cancelled(),
        }

    def groups(self, year=2027):
        """{الاسم: المجموعة} لكل قيد في القاعدة؛ كل قيد في مجموعة واحدة، وخاصيته تطابقها."""
        found = {}
        for name in ("current", "open_from_previous", "archived"):
            for entry in getattr(Entry.objects, name)(year):
                self.assertNotIn(entry.pk, found)
                self.assertEqual(entry.is_archived, name == "archived")
                found[entry.pk] = name
        self.assertEqual(len(found), Entry.objects.count())
        return found


class YearBoundaryTests(ArchiveTestCase):
    def test_year_boundary_baghdad(self):
        waiting = self.pending()
        self.at(LAST_MINUTE)
        last = [self.register(), self.approve(self.pending())]
        self.at(MIDNIGHT)
        first = [self.register(), self.approve(waiting)]
        self.assertEqual([(entry.year, entry.number, entry.dated_on) for entry in last], [
            (2026, 18, date(2026, 12, 31)), (2026, 40, date(2026, 12, 31)),
        ])
        self.assertEqual([(entry.year, entry.number, entry.dated_on) for entry in first], [
            (2027, 1, date(2027, 1, 1)), (2027, 1, date(2027, 1, 1)),
        ])
        self.assertEqual([entry.reference for entry in first], ["1/2027", "4/1/1"])

    def test_december_draft_is_listed_in_january_then_takes_new_year_number(self):
        draft, pending = self.create(), self.pending()
        self.at(JANUARY)
        self.assertEqual(self.groups(), {draft.pk: "current", pending.pk: "current"})
        approved = self.approve(pending)
        self.assertEqual((approved.year, approved.number), (2027, 1))

    def test_received_in_december_registered_in_january_keeps_received_date(self):
        self.at(JANUARY)
        entry = self.register(received_on=date(2026, 12, 30))
        self.assertEqual((entry.reference, entry.received_on), ("1/2027", date(2026, 12, 30)))
        self.assertEqual(self.groups(), {entry.pk: "current"})


class ArchivedTests(ArchiveTestCase):
    def test_nothing_is_archived_in_its_own_year(self):
        self.one_of_each()
        self.at(LAST_MINUTE)
        self.assertEqual(set(self.groups(2026).values()), {"current"})

    def test_closed_goes_to_archive_open_stays_visible(self):
        made = self.one_of_each()
        self.at(MIDNIGHT)
        groups = self.groups()
        self.assertEqual({name: groups[entry.pk] for name, entry in made.items()}, {
            "registered": "open_from_previous",
            "closed": "archived",
            "draft": "current",
            "pending": "current",
            "approved": "open_from_previous",
            "issued": "archived",
            "cancelled": "archived",
        })

    def test_open_from_previous_moves_to_its_year_when_completed(self):
        made = self.one_of_each()
        self.at(JANUARY)
        self.on_incoming("close_incoming", made["registered"], "للحفظ والعلم")
        self.sign(made["approved"])
        for name in ("registered", "approved"):
            entry = self.fresh(made[name])
            self.assertTrue(entry.is_archived, name)
            self.assertEqual(entry.year, 2026)

    def test_corrected_report_leaves_the_archive_by_itself(self):
        entry = self.report_entry(status=Status.ISSUED)
        first = self.version(entry.report, 1)
        self.sign(entry, self.director, report_version_id=first.pk)
        self.at(JANUARY)
        self.assertEqual(self.groups(), {entry.pk: "archived"})
        self.version(entry.report, 2, is_watermarked=True)
        self.assertEqual(self.groups(), {entry.pk: "archived"})
        corrected = self.version(entry.report, 3)
        self.assertEqual(self.groups(), {entry.pk: "open_from_previous"})
        self.sign(entry, self.director, report_version_id=corrected.pk)
        self.assertEqual(self.groups(), {entry.pk: "archived"})

    def test_archived_is_read_only(self):
        """على المدير نفسه، وفي الخدمات لا في الصفحات وحدها."""
        closed, issued, cancelled = self.closed(actor=self.director, engagement=self.engagement), self.issued(), self.cancelled()
        self.sign(issued)  # نسختان، فيجوز سحب إحداهما لو كان مفتوحاً
        scan, signed = closed.files.get(), files.active_files(issued, FileRole.SIGNED).first()
        self.at(JANUARY)
        writes = {
            "edit": lambda: self.on_incoming("update_incoming", closed, self.data(subject="آخر")),
            "upload": lambda: self.on_incoming("add_file", closed, note(), pan_attestation=True),
            "withdraw": lambda: incoming.withdraw_file(scan.pk, "خطأ", actor=self.director, ip=IP, no_file_reason="ورقي"),
            "unlink": lambda: self.call("link_engagement", closed, None, actor=self.director),
            "close": lambda: self.on_incoming("close_incoming", closed, "سبب"),
            "lower": lambda: self.call("reclassify", closed, Classification.PUBLIC, Circulation.LIMITED, actor=self.director),
            "lower circulation": lambda: self.call(
                "reclassify", issued, Classification.TOP_SECRET, Circulation.PUBLIC, actor=self.director
            ),
            "sign": lambda: self.sign(issued, self.director),
            "sign cancelled": lambda: self.sign(cancelled, self.director),
            "withdraw signed": lambda: outgoing.withdraw_file(signed.pk, "خطأ", actor=self.director, ip=IP),
            "link": lambda: self.call("link_engagement", issued, self.engagement.pk, actor=self.director),
            "cancel": lambda: self.call("cancel", issued, "سبب", actor=self.director),
            "edit letter": lambda: self.update(issued, self.director, subject="آخر"),
            "attach": lambda: self.attach(issued, self.director),
        }
        for name, write in writes.items():
            with self.subTest(name):
                error = self.assertRefused(write)
                if name not in ("close", "cancel", "edit letter", "attach"):  # ترفضها الحالة قبل الأرشفة وبعدها
                    self.assertIn(ARCHIVED, " ".join(error.messages))
        self.assertFalse(can_edit_record(self.director, closed))

    def test_raising_classification_of_archived_is_allowed(self):
        closed, issued = self.closed(), self.issued()
        self.at(JANUARY)
        for entry, actor in ((closed, self.registrar), (issued, self.preparer)):
            raised = self.call("reclassify", entry, Classification.TOP_SECRET, Circulation.LIMITED, actor=actor)
            self.assertEqual(raised.classification, Classification.TOP_SECRET)
            self.assertTrue(raised.is_archived)
        with self.assertRaises(PermissionDenied):
            self.call("reclassify", closed, Classification.PUBLIC, Circulation.LIMITED, actor=self.registrar)


class ReopenTests(ArchiveTestCase):
    def test_reopen_requires_reason_and_head(self):
        made = [self.closed(), self.issued(), self.cancelled(), self.approved()]
        self.at(JANUARY)
        for entry in made[:3]:
            before = (entry.reference, entry.subject)
            self.assertRefused(self.reopen, entry, " ")
            self.assertRefused(self.reopen, entry, actor=entry.created_by, error=PermissionDenied)
            opened = self.reopen(entry, "ورد ملحق", self.deputy)
            self.assertEqual((opened.reference, opened.subject), before)
            self.assertEqual(self.groups()[entry.pk], "open_from_previous")
            self.assertEqual(self.events("entry_reopened").get(object_id=entry.pk).detail["reason"], "ورد ملحق")
            self.assertRefused(self.reopen, entry)
        self.assertEqual([self.fresh(entry).status for entry in made[:3]], [Status.REGISTERED, Status.ISSUED, Status.CANCELLED])
        self.assertRefused(self.reopen, made[3])  # مفتوح أصلاً

    def test_outgoing_of_this_year_has_nothing_to_reopen(self):
        self.assertRefused(self.reopen, self.issued())

    def test_reason_of_top_secret_entry_is_not_recorded(self):
        entry = self.issued(classification=Classification.TOP_SECRET)
        self.at(JANUARY)
        self.reopen(entry, "سبب حساس")
        self.assertNotIn("سبب حساس", str(self.events("entry_reopened").get().detail))
        self.assertEqual(self.fresh(entry).reopen_reason, "سبب حساس")

    def test_reason_stays_on_the_entry_after_it_returns(self):
        """سبب آخر إعادة فتح يبقى في القيد بعد إغلاقه أو توقيعه أو أرشفته، وفي حدث القيد العادي."""
        closed, issued, cancelled = self.closed(), self.issued(), self.cancelled()
        self.at(JANUARY)
        for entry in (closed, issued, cancelled):
            self.assertEqual(self.reopen(entry, "سبب أول").reopen_reason, "سبب أول")
        self.on_incoming("close_incoming", closed, "اكتمل")
        self.sign(issued)
        self.rearchive(cancelled)
        for entry in (closed, issued, cancelled):
            self.assertEqual(self.fresh(entry).reopen_reason, "سبب أول")
        self.assertEqual(self.reopen(closed, "سبب ثانٍ").reopen_reason, "سبب ثانٍ")
        reasons = [event.detail["reason"] for event in self.events("entry_reopened").filter(object_id=closed.pk)]
        self.assertCountEqual(reasons, ["سبب أول", "سبب ثانٍ"])

    def test_only_heads_withdraw_after_reopening(self):
        issued = self.issued()
        newer = self.sign(issued)  # رفعها المُعدّ، ومعها نسخة المدير
        older = files.active_files(issued, FileRole.SIGNED).exclude(pk=newer.pk).get()
        self.assertEqual(outgoing.withdrawable(self.preparer, self.fresh(issued), [older, newer]), [newer])
        self.at(JANUARY)
        self.reopen(issued)
        entry = self.fresh(issued)
        self.assertEqual(outgoing.withdrawable(self.preparer, entry, [older, newer]), [])
        self.assertEqual(outgoing.withdrawable(self.director, entry, [older, newer]), [older, newer])
        with self.assertRaises(PermissionDenied):
            outgoing.withdraw_file(newer.pk, "خطأ", actor=self.preparer, ip=IP)
        outgoing.withdraw_file(newer.pk, "خطأ", actor=self.director, ip=IP)
        self.assertEqual(outgoing.withdrawable(self.director, entry, [older]), [])
        self.assertRefused(lambda: outgoing.withdraw_file(older.pk, "خطأ", actor=self.director, ip=IP))

    def test_reopened_returns_after_completion(self):
        closed, issued, cancelled = self.closed(), self.issued(), self.cancelled()
        self.at(JANUARY)
        for entry in (closed, issued, cancelled):
            self.reopen(entry)
        self.on_incoming("close_incoming", closed, "اكتمل")
        self.sign(issued)
        self.rearchive(cancelled)
        self.assertEqual(set(self.groups().values()), {"archived"})
        self.assertEqual(
            set(self.events("entry_rearchived").values_list("object_id", flat=True)), {str(issued.pk), str(cancelled.pk)}
        )

    def test_reopened_letter_opens_link_classification_and_signed_copy_only(self):
        issued = self.issued()
        self.at(JANUARY)
        self.reopen(issued)
        self.call("link_engagement", issued, self.engagement.pk, actor=self.director)
        self.call("reclassify", issued, Classification.RESTRICTED, Circulation.LIMITED, actor=self.director)
        self.assertRefused(self.update, issued, self.director, subject="آخر")
        self.assertRefused(self.attach, issued, self.director)
        self.assertRefused(self.call, "cancel", issued, "سبب", actor=self.director)

    def test_returning_to_the_archive_gives_no_right_back(self):
        """مسح `reopened_at` لا يعيد إلى المُعدّ أو المُسجِّل حق تغيير سقط عنه."""
        closed, issued, cancelled = self.closed(), self.issued(), self.cancelled()
        self.at(JANUARY)
        for entry in (closed, issued, cancelled):
            self.reopen(entry)
        self.assertFalse(can_edit_record(self.registrar, self.fresh(closed)))
        self.assertRefused(self.rearchive, closed)  # لو قُبل لعاد التعديل إلى المُسجِّل
        self.assertIsNotNone(self.fresh(closed).reopened_at)
        self.on_incoming("close_incoming", closed, "اكتمل")
        self.sign(issued, self.preparer)
        self.rearchive(cancelled)
        for entry, service in ((closed, incoming), (issued, outgoing), (cancelled, outgoing)):
            entry = self.fresh(entry)
            can = service.allowed_actions(entry.created_by, entry)
            self.assertEqual({name for name, allowed in can.items() if allowed}, {"reclassify"})
            self.assertFalse(service.withdrawable(entry.created_by, entry, list(files.active_files(entry))))
            with self.assertRaises(ValidationError):
                self.call("link_engagement", entry, self.engagement.pk, actor=self.director)

    def test_reopened_cancelled_stays_cancelled_with_its_number(self):
        entry = self.cancelled()
        self.at(JANUARY)
        opened = self.reopen(entry)
        self.assertEqual((opened.status, opened.reference, opened.year), (Status.CANCELLED, entry.reference, 2026))
        self.assertEqual(self.approved().number, 1)

    def test_reopened_cancelled_refuses_signed_copy(self):
        entry = self.cancelled()
        self.at(JANUARY)
        self.reopen(entry)
        self.assertFalse(outgoing.allowed_actions(self.director, self.fresh(entry))["sign"])
        self.assertRefused(self.sign, entry, self.director)

    def test_rearchive_is_for_head_and_reopened_complete_letters(self):
        issued, approved = self.issued(), self.approved()
        report = self.report_entry(status=Status.ISSUED)
        self.version(report.report, 1)
        Entry.objects.filter(pk=report.pk).update(reopened_at=DECEMBER)
        self.at(JANUARY)
        self.assertRefused(self.rearchive, issued)  # مؤرشف
        self.assertRefused(self.rearchive, approved)  # لم يُعَد فتحه
        self.assertRefused(self.rearchive, report)  # ينتظر نسخته الموقّعة
        self.reopen(issued)
        self.assertRefused(self.rearchive, issued, self.preparer, error=PermissionDenied)

    def test_older_report_copy_does_not_return_it(self):
        entry = self.report_entry(status=Status.ISSUED)
        old, latest = self.version(entry.report, 1), self.version(entry.report, 2)
        self.sign(entry, self.director, report_version_id=latest.pk)
        self.at(JANUARY)
        self.reopen(entry)
        self.sign(entry, self.director, report_version_id=old.pk)
        self.assertEqual(self.groups(), {entry.pk: "open_from_previous"})
        self.sign(entry, self.director, report_version_id=latest.pk)
        self.assertEqual(self.groups(), {entry.pk: "archived"})

    def test_out_of_scope_is_404(self):
        entry = self.cancelled()
        self.at(JANUARY)
        for name, args in (("reopen", ("سبب",)), ("rearchive", ())):
            with self.subTest(name), self.assertRaises(Http404):
                self.call(name, entry, *args, actor=self.other_head)

    def test_audit_failure_changes_nothing(self):
        entry = self.cancelled()
        self.at(JANUARY)
        with mock.patch("apps.auditlog.service.record", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.reopen(entry)
        self.assertTrue(self.fresh(entry).is_archived)

    @skipUnlessDBFeature("has_select_for_update")
    def test_rows_are_locked_before_the_first_event(self):
        issued, cancelled = self.issued(), self.cancelled()
        self.at(JANUARY)
        self.reopen(issued)
        for name, action in {
            "reopen": lambda: self.reopen(cancelled),
            "rearchive": lambda: self.rearchive(cancelled),
            "sign reopened": lambda: self.sign(issued),
        }.items():
            with self.subTest(name), CaptureQueriesContext(connection) as captured:
                action()
            assert_rows_locked_before_first_event(self, captured)


class ArchivePageTestCase(ArchiveTestCase):
    def setUp(self):
        super().setUp()
        for user in self.users.values():
            enable_mfa(user)

    def as_user(self, user, **extra):
        client = super().as_user(user, **extra)
        # القيمة الابتدائية للحقل مرتبطة بالساعة الحقيقية، فتُعدّ الجلسة خاملة تحت الساعة الثابتة
        UserSession.objects.filter(user=user).update(last_seen_at=self.clock.return_value)
        return client

    def rows(self, response):
        return set(response.context["page_obj"].object_list)

    def messages(self, response):
        return " ".join(str(message) for message in response.context["messages"])


class RegisterInJanuaryTests(ArchivePageTestCase):
    def test_list_separates_previous_years_and_leaves_archived_out(self):
        made = self.one_of_each()
        self.at(JANUARY)
        new = self.register(subject="قيد كانون الثاني")
        response = self.get(self.director, "entry_list")
        self.assertEqual(self.rows(response), {made["draft"], made["pending"], new})
        self.assertEqual(set(response.context["previous"]), {made["registered"], made["approved"]})
        self.assertContains(response, "مفتوح من سنوات سابقة")
        self.assertContains(response, "2026/12/20")
        self.assertEqual([tab["count"] for tab in response.context["tabs"]], [5, 3, 2, 0, 3, 0])
        incoming_only = self.get(self.director, "entry_list", query={"direction": "incoming"})
        self.assertEqual((self.rows(incoming_only), list(incoming_only.context["previous"])), ({new}, [made["registered"]]))

    def test_no_previous_group_in_the_first_year(self):
        self.register()
        self.assertNotContains(self.get(self.director, "entry_list"), "مفتوح من سنوات سابقة (")

    def test_long_previous_group_is_cut_with_a_way_to_the_rest(self):
        for number in range(12):
            self.register(subject=f"مفتوح {number}")
        self.at(JANUARY)
        response = self.get(self.director, "entry_list")
        self.assertEqual((len(response.context["previous"]), response.context["previous_total"]), (10, 12))
        self.assertContains(response, "?previous=1")
        everything = self.get(self.director, "entry_list", query={"previous": "1"})
        self.assertEqual((len(self.rows(everything)), list(everything.context["previous"])), (12, []))

    def test_search_points_to_the_archive_only_within_scope(self):
        entry = self.closed(subject="كشوفات الربع الرابع")
        self.at(JANUARY)
        for user, count in ((self.director, 1), (self.registrar, 1), (self.other_head, 0)):
            with self.subTest(user=user.username):
                response = self.get(user, "entry_list", query={"q": "كشوفات", "direction": "incoming", "status": "registered"})
                self.assertEqual(response.context["archived_matches"], count)
                link = re.search(r'href="([^"]*/archive/\?[^"]+)"', response.content.decode())
                self.assertEqual(bool(link), bool(count))
                if link:
                    found = self.as_user(user).get(link[1].replace("&amp;", "&"))
                    self.assertEqual(self.rows(found), {entry})
        self.assertEqual(self.get(self.director, "entry_list", query={"q": "لا وجود له"}).context["archived_matches"], 0)

    def test_awaiting_filter_and_label_cover_previous_years(self):
        approved = self.approved()
        self.at(JANUARY)
        response = self.get(self.director, "entry_list", query={"awaiting_signed": "1"})
        self.assertEqual(list(response.context["previous"]), [approved])
        self.assertContains(response, "بانتظار النسخة الموقّعة", count=2)  # المرشح وحالة الصف


class ArchivePagesTests(ArchivePageTestCase):
    def test_empty_archive_in_the_first_year(self):
        self.closed()
        for prefix, words in (("", "لا قيود مؤرشفة بعد"), ("/en", "No archived entries yet")):
            response = self.as_user(self.director).get(prefix + reverse("correspondence:archive"))
            self.assertContains(response, words)

    def test_archive_lists_each_year_with_both_registers(self):
        self.closed(), self.closed(), self.cancelled()
        self.at(JANUARY)
        second = self.closed()
        self.at(datetime(2028, 1, 3, tzinfo=UTC))
        response = self.get(self.director, "archive")
        self.assertEqual(
            [(row["year"], row["outgoing"], row["incoming"]) for row in response.context["years"]], [(2027, 0, 1), (2026, 1, 2)]
        )
        self.assertContains(response, reverse("correspondence:archive_year", args=[2026]) + "?direction=outgoing")
        page = self.get(self.director, "archive_year", 2027)
        self.assertEqual(self.rows(page), {second})
        self.assertEqual([tab["count"] for tab in page.context["tabs"]], [1, 0, 1])

    def test_archive_scope_matches_visible_entries(self):
        self.one_of_each()
        self.closed(actor=self.member_auditor, engagement=self.engagement)
        self.closed(actor=self.director, classification=Classification.TOP_SECRET)
        self.issued(actor=self.member_auditor, engagement=self.engagement)
        self.at(JANUARY)
        for user in (self.director, self.division_head, self.member_auditor, self.registrar, self.preparer, self.other_head):
            with self.subTest(user=user.username):
                expected = {entry for entry in visible_entries(user) if entry.is_archived}
                self.assertEqual(self.rows(self.get(user, "archive_year", 2026)), expected)
                years = self.get(user, "archive").context["years"]
                self.assertEqual(sum(row["outgoing"] + row["incoming"] for row in years), len(expected))
                self.assertEqual(self.rows(self.get(user, "archive", query={"q": "طلب"})), expected)
        for user in (self.viewer, self.sysadmin, self.auditee):
            self.assertEqual(self.get(user, "archive").status_code, 403)
            self.assertEqual(self.get(user, "archive_year", 2026).status_code, 403)

    def test_year_page_filters_and_partial(self):
        closed, cancelled = self.closed(), self.cancelled()
        self.at(JANUARY)
        for query, expected in (
            ({"direction": "outgoing"}, {cancelled}),
            ({"status": "closed"}, {closed}),
            ({"q": cancelled.reference}, {cancelled}),
            ({"from": "2026/12/21"}, set()),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.rows(self.get(self.director, "archive_year", 2026, query=query)), expected)
        for name, args in (("archive", ()), ("archive_year", (2026,))):
            url = reverse(f"correspondence:{name}", args=args)
            self.assertNotContains(self.as_user(self.director).get(url, HTTP_HX_REQUEST="true"), "<html")

    def test_only_finished_years_have_a_page(self):
        self.at(JANUARY)
        for year in (0, 1, 1999, 2027, 2028, 99999):
            self.assertEqual(self.get(self.director, "archive_year", year).status_code, 404)
        self.assertContains(self.get(self.director, "archive_year", 2026), "لا قيود مؤرشفة من سنة")

    def test_archived_file_is_read_with_the_same_scope(self):
        entry = self.closed()
        row = entry.files.get()
        self.at(JANUARY)
        for name in ("file_preview", "file_download"):
            self.assertEqual(self.get(self.registrar, name, row.pk).status_code, 200)
            self.assertEqual(self.get(self.other_head, name, row.pk).status_code, 404)
        self.assertEqual(self.get(self.other_head, "entry_detail", entry.pk).status_code, 404)

    def test_query_count_does_not_grow(self):
        def queries(name, *args):
            with CaptureQueriesContext(connection) as captured:
                self.as_user(self.director).get(reverse(f"correspondence:{name}", args=args))
            return len(captured)

        self.closed(), self.issued(), self.register()
        self.at(JANUARY)
        pages = (("entry_list",), ("archive",), ("archive_year", 2026))
        before = [queries(*page) for page in pages]
        self.at(DECEMBER)
        for _ in range(3):
            self.closed(), self.issued(), self.register()
        self.at(JANUARY)
        self.assertEqual([queries(*page) for page in pages], before)


class ArchivedEntryPageTests(ArchivePageTestCase):
    ROUTES = {
        "edit": "incoming_edit", "add_file": "file_upload", "close": "incoming_close", "reopen": "entry_reopen",
        "rearchive": "entry_rearchive", "sign": "signed_upload", "reclassify": "entry_reclassify", "link": "entry_link",
        "cancel": "cancel",
    }

    def states(self):
        """مؤرشف ومعاد الفتح من كل حالة مكتملة، ومفتوح من السنة السابقة."""
        made = {
            f"{state} {name}": build(engagement=self.engagement, actor=self.member_auditor)
            for name, build in (("closed", self.closed), ("issued", self.issued), ("cancelled", self.cancelled))
            for state in ("archived", "reopened")
        }
        made["open approved"] = self.approved(engagement=self.engagement, actor=self.member_auditor)
        made["open registered"] = self.register(engagement=self.engagement, actor=self.member_auditor)
        self.at(JANUARY)
        for state, entry in made.items():
            if state.startswith("reopened"):
                self.reopen(entry)
        return {state: self.fresh(entry) for state, entry in made.items()}

    def payload(self, action, entry):
        return {
            "edit": lambda: {
                "party_type": "external", "party_name": "جهة", "received_on": "2026/12/20", "received_via": "paper", "subject": "آخر",
            },
            "add_file": lambda: {"file": note(), "pan_attestation": "on"},
            "sign": lambda: {"file": other_pdf(), "pan_attestation": "on", "match_attested": "on"},
            "reclassify": lambda: {"classification": "top_secret", "circulation_scope": "limited_distribution"},
            "link": lambda: {"engagement": ""},
        }.get(action, lambda: {"reason": "سبب"})()

    def accepted(self, user, action, entry):
        with transaction.atomic():
            before = AuditEvent.objects.count()
            response = self.post(user, self.ROUTES[action], entry.pk, data=self.payload(action, entry))
            done = response.status_code == 302 and AuditEvent.objects.count() > before
            transaction.set_rollback(True)
        return done

    def test_rendered_actions_are_what_the_server_accepts(self):
        offered = set()
        for state, entry in self.states().items():
            for user in (self.director, self.deputy, self.division_head, self.member_auditor):
                html = self.get(user, "entry_detail", entry.pk).content.decode()
                for action, name in self.ROUTES.items():
                    with self.subTest(state=state, user=user.username, action=action):
                        url = reverse(f"correspondence:{name}", args=[entry.pk])
                        shown = f'{"href" if action == "edit" else "action"}="{url}"' in html
                        self.assertEqual(shown, self.accepted(user, action, entry))
                        if shown:
                            offered.add((state.split()[0], action))
        self.assertEqual({action for state, action in offered if state == "archived"}, {"reopen", "reclassify"})
        self.assertEqual({action for _, action in offered}, set(self.ROUTES))

    def test_each_state_has_one_primary_action_at_most(self):
        for state, entry in self.states().items():
            for user in (self.director, self.member_auditor):
                with self.subTest(state=state, user=user.username):
                    html = self.get(user, "entry_detail", entry.pk).content.decode()
                    head = html.split('class="uas-head__actions"')[1].split('class="uas-meta"')[0]
                    head = re.sub(r'<details class="uas-menu">(.*?</summary>)\s*<div>.*?</div>\s*</details>', r"\1", head, flags=re.S)
                    self.assertLessEqual(len(re.findall(r'data-variant="primary"', head)), 1)

    def test_archived_classification_offers_raising_only(self):
        entry = self.closed()
        top = self.closed(classification=Classification.TOP_SECRET)
        self.at(JANUARY)
        form = self.get(self.director, "entry_detail", entry.pk).context["reclassify_form"]
        self.assertEqual([value for value, _ in form.fields["classification"].choices], ["secret", "top_secret"])
        self.assertIsNone(self.get(self.director, "entry_detail", top.pk).context["reclassify_form"])

    def test_notice_says_read_only_and_what_the_reader_may_do(self):
        entry = self.closed(actor=self.member_auditor, engagement=self.engagement)
        self.at(JANUARY)
        url = reverse("correspondence:entry_detail", args=[entry.pk])
        for user, ar, en in (
            (self.director, "بسبب يُحفظ في القيد", "reason, which is kept on the entry"),
            (self.member_auditor, "ويمكنك رفع تصنيفه", "You can raise its classification"),
            (self.division_head, "يعيد فتحه مدير القسم أو معاونه", "Only the Head of Department or deputy can reopen it"),
        ):
            with self.subTest(user=user.username):
                self.assertContains(self.as_user(user).get(url), ARCHIVED)
                self.assertContains(self.as_user(user).get(url), ar)
                page = self.as_user(user).get("/en" + url)
                self.assertContains(page, "read-only")
                self.assertContains(page, en)
        # رابط الرجوع إلى أرشيف سنته
        self.assertContains(self.as_user(self.director).get(url), f'href="{reverse("correspondence:archive_year", args=[2026])}"')

    def test_reopening_reason_is_shown_on_the_entry(self):
        entry = self.closed(engagement=self.engagement, actor=self.member_auditor)
        top = self.closed(classification=Classification.TOP_SECRET)
        self.at(JANUARY)
        self.assertNotContains(self.get(self.director, "entry_detail", entry.pk), "سبب إعادة الفتح</dt>")
        for target, readers in ((entry, (self.member_auditor, self.director)), (top, (self.registrar, self.director))):
            self.post(self.director, "entry_reopen", target.pk, data={"reason": "ورد ملحق سري"})
            for reader in readers:
                with self.subTest(reader=reader.username):
                    self.assertContains(self.get(reader, "entry_detail", target.pk), "ورد ملحق سري")
            self.assertEqual(self.get(self.other_head, "entry_detail", target.pk).status_code, 404)

    def test_reopened_report_has_its_own_wording(self):
        entry = self.report_entry(status=Status.ISSUED)
        self.sign(entry, self.director, report_version_id=self.version(entry.report, 1).pk)
        self.at(JANUARY)
        self.reopen(entry)
        page = self.get(self.director, "entry_detail", entry.pk)
        self.assertContains(page, "نسخة موقّعة لآخر إصدار من التقرير")
        self.assertNotContains(page, "تتغير مهمته")

    def test_query_count_does_not_depend_on_the_number_of_files(self):
        """الصفحة وحدها؛ والخدمات تعيد القراءة على الصف المقفل."""
        incoming_entry, letter = self.closed(actor=self.director), self.issued()
        self.at(JANUARY)
        for entry in (incoming_entry, letter):
            self.reopen(entry)

        def queries(entry):
            client = self.as_user(self.director)
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(client.get(reverse("correspondence:entry_detail", args=[entry.pk])).status_code, 200)
            return len(captured)

        def copy_files(entry, role):
            row = files.active_files(entry, role).first()
            for number in range(4):
                EntryFile.objects.create(
                    entry=entry, role=role, file=row.file.name, original_filename=f"{number}.pdf", content_type=row.content_type,
                    size_bytes=1, sha256="0" * 64, uploaded_by=self.director,
                )

        for entry, role in ((incoming_entry, FileRole.ORIGINAL), (letter, FileRole.SIGNED)):
            with self.subTest(direction=entry.direction):
                before = queries(entry)
                copy_files(entry, role)
                self.assertEqual(queries(entry), before)

    def test_completing_says_where_the_entry_went(self):
        entry, reopened = self.register(), self.cancelled()
        self.at(JANUARY)
        response = self.post(self.director, "incoming_close", entry.pk, data={"preset": "keep"}, follow=True)
        self.assertIn("أرشيف سنة 2026", self.messages(response))
        self.reopen(reopened)
        response = self.post(self.director, "entry_rearchive", reopened.pk, follow=True)
        self.assertIn("أرشيف سنة 2026", self.messages(response))

    def test_edit_page_open_across_midnight_is_refused_clearly(self):
        entry = self.closed()
        self.at(LAST_MINUTE)
        self.assertEqual(self.get(self.director, "incoming_edit", entry.pk).status_code, 200)
        self.at(MIDNIGHT)
        response = self.post(self.director, "incoming_edit", entry.pk, data={**self.payload("edit", entry), "subject": "نص كُتب"})
        self.assertContains(response, ARCHIVED)
        self.assertContains(response, "نص كُتب")
        self.assertEqual(self.fresh(entry).subject, entry.subject)
        opened = self.get(self.director, "incoming_edit", entry.pk, follow=True)
        self.assertRedirects(opened, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertIn(ARCHIVED, self.messages(opened))
        upload_reply = self.post(self.director, "file_upload", entry.pk, data=self.payload("add_file", entry), follow=True)
        self.assertIn(ARCHIVED, self.messages(upload_reply))
        self.assertEqual(EntryFile.objects.filter(entry=entry).count(), 1)
