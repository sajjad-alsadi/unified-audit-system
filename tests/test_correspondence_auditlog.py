"""سجل التدقيق لا يكشف تفاصيل قيد البريد لمن لا يراه (docs/specs/correspondence.md §10)."""
import io
import json
import uuid

import openpyxl
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.correspondence.models import Classification, Circulation, Entry
from tests.test_correspondence_files import upload
from tests.test_correspondence_incoming import IP, SECRET_WORDS, IncomingTestCase
from tests.test_correspondence_views import PageMixin

HIDDEN = {
    "ar": "التفاصيل محجوبة: القيد خارج نطاق اطلاعك في سجل البريد.",
    "en": "Details hidden: this entry is outside your access in the correspondence register.",
}
PREFIX = {"ar": "", "en": "/en"}
EVENT, OBJECT_ID, DETAIL = 1, 5, 7  # أعمدة التصدير


class AuditLogIsolationTestCase(PageMixin, IncomingTestCase):
    """قيد «سري» سجّله مسؤول شعبة، في أحداثه موضوعه القديم والجديد واسم ملفه وأسباب إجراءاته."""

    def setUp(self):
        super().setUp()
        self.registrar = self.reviewer
        self.entry = self.register([upload("ملف حساس.pdf"), upload("b.pdf")], subject="موضوع حساس", party_name="جهة حساسة")
        self.call("update_incoming", self.entry, self.data(subject="موضوع حساس ثانٍ", party_name="جهة حساسة"))
        self.call("withdraw_file", self.entry.files.get(original_filename="ملف حساس.pdf"), "سبب حساس")
        self.close(self.entry, "سبب حساس")
        self.revealing = [event for event in self.entry_events() if self.reveals(json.dumps(event.detail, ensure_ascii=False))]
        self.assertEqual(
            {event.event_code for event in self.revealing},
            {"incoming_updated", "correspondence_file_uploaded", "correspondence_file_withdrawn", "incoming_closed"},
        )

    def entry_events(self):
        return list(AuditEvent.objects.filter(object_type__in=["Entry", "EntryFile"]))

    def reveals(self, text):
        return [word for word in SECRET_WORDS if word in text]

    def open(self, user, url, lang="ar", dialog=False, **query):
        response = self.as_user(user).get(PREFIX[lang] + url, query, **({"HTTP_X_UAS_EDITOR": "1"} if dialog else {}))
        self.assertEqual(response.status_code, 200)
        return response

    def detail(self, user, event, lang="ar", dialog=False):
        return self.open(user, reverse("auditlog:detail", args=[event.pk]), lang, dialog).content.decode()

    def exported(self, user, lang="ar", **query):
        response = self.open(user, reverse("auditlog:export"), lang, **query)
        sheet = openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content))).active
        return [[cell.value for cell in row] for row in sheet.iter_rows(min_row=2)]


class HiddenDetailTests(AuditLogIsolationTestCase):
    def assertHidden(self, user):
        for lang, message in HIDDEN.items():
            for event in self.revealing:
                for dialog in (False, True):
                    with self.subTest(user=user.username, lang=lang, event=event.event_code, dialog=dialog):
                        page = self.detail(user, event, lang, dialog)
                        self.assertEqual(self.reveals(page), [])
                        self.assertIn(message, page)
                        # الحدث نفسه باقٍ: رمزه وفاعله وكائنه
                        for kept in (event.event_code, event.username_snapshot, event.object_id):
                            self.assertIn(kept, page)
            with self.subTest(user=user.username, lang=lang, surface="export"):
                rows = {(row[OBJECT_ID], row[EVENT]): row for row in self.exported(user, lang)}
                self.assertEqual(self.reveals(str(rows)), [])
                ours = [row for row in rows.values() if row[4] in ("Entry", "EntryFile")]
                self.assertEqual({row[DETAIL] for row in ours}, {message})

    def assertShown(self, user):
        for lang, message in HIDDEN.items():
            for event in self.revealing:
                with self.subTest(user=user.username, lang=lang, event=event.event_code):
                    page = self.detail(user, event, lang)
                    self.assertTrue(self.reveals(page))
                    self.assertNotIn(message, page)
            with self.subTest(user=user.username, lang=lang, surface="export"):
                rows = self.exported(user, lang)
                texts = [row[DETAIL] for row in rows]
                self.assertNotIn(message, texts)
                for event in self.revealing:
                    self.assertIn(json.dumps(event.detail, ensure_ascii=False), texts)

    def test_secret_entry(self):
        for user in (self.sysadmin, self.other_head):
            self.assertHidden(user)
        for user in (self.director, self.deputy, self.reviewer):
            self.assertShown(user)

    def test_entry_raised_to_top_secret_later(self):
        Entry.objects.filter(pk=self.entry.pk).update(engagement=self.engagement)
        self.assertShown(self.division_head)  # قيد مهمة شعبته
        self.call("reclassify", self.entry, Classification.TOP_SECRET, Circulation.LIMITED, actor=self.director)
        for user in (self.division_head, self.other_head, self.sysadmin):
            self.assertHidden(user)
        for user in (self.director, self.reviewer):
            self.assertShown(user)

    def test_list_and_object_history_show_the_event_without_its_text(self):
        for user in (self.sysadmin, self.other_head):
            for lang in HIDDEN:
                for event in self.revealing:
                    history = reverse("auditlog:object_history", args=[event.object_type, event.object_id])
                    for url, dialog in ((history, False), (history, True), (reverse("auditlog:list"), False)):
                        with self.subTest(user=user.username, lang=lang, url=url, dialog=dialog):
                            page = self.open(user, url, lang, dialog).content.decode()
                            self.assertEqual(self.reveals(page), [])
                            self.assertIn(reverse("auditlog:detail", args=[event.pk]), page)

    def test_no_filter_matches_the_hidden_text(self):
        for name in ("q", "username", "event_code", "object_type", "detail"):
            with self.subTest(filter=name):
                everything = self.open(self.sysadmin, reverse("auditlog:list")).context["page_obj"].paginator.count
                found = self.open(self.sysadmin, reverse("auditlog:list"), **{name: "حساس"}).context["page_obj"].paginator.count
                self.assertIn(found, (0, everything))


class UnresolvedEntryTests(AuditLogIsolationTestCase):
    def test_deleted_or_missing_entry_is_hidden_from_scoped_readers_only(self):
        draft = self.outgoing(created_by=self.reviewer, is_deleted=True)
        cases = {
            "محذوف": {"object_type": "Entry", "object_id": draft.pk},
            "لا وجود له": {"object_type": "Entry", "object_id": uuid.uuid4()},
            "معرّف غير صالح": {"object_type": "Entry", "object_id": "17"},
            "ملف قيد محذوف": {"object_type": "EntryFile", "object_id": uuid.uuid4(), "entry_id": str(draft.pk)},
            "ملف بلا قيد": {"object_type": "EntryFile", "object_id": uuid.uuid4()},
            "ملف بقيد غير صالح": {"object_type": "EntryFile", "object_id": uuid.uuid4(), "entry_id": ["x"]},
        }
        for name, fields in cases.items():
            event = record("entry_linked", actor=self.reviewer, reason="سبب حساس", **fields)
            for user in (self.sysadmin, self.other_head, self.reviewer):
                with self.subTest(case=name, user=user.username):
                    page = self.detail(user, event)
                    self.assertIn(HIDDEN["ar"], page)
                    self.assertEqual(self.reveals(page), [])
            with self.subTest(case=name, user="director"):
                self.assertEqual(self.reveals(self.detail(self.director, event)), ["سبب حساس"])


class RegisterExportTests(AuditLogIsolationTestCase):
    def test_row_count_is_hidden_from_scoped_readers(self):
        """عدد القيود يُقارن بكشف القارئ فيُعرف منه كم حُجب عنه، ولو كان هو من ولّد الكشف."""
        fields = {"direction": "both", "date_from": "2026-01-01", "date_to": "2026-12-31", "rows": 7319}
        events = [record("register_exported", actor=actor, object_type="Register", **fields) for actor in (self.director, self.reviewer)]
        events[0].refresh_from_db()  # PostgreSQL يعيد ترتيب مفاتيح التفاصيل
        for user, hidden in (
            (self.sysadmin, True), (self.other_head, True), (self.reviewer, True), (self.director, False), (self.deputy, False),
        ):
            for lang, message in HIDDEN.items():
                with self.subTest(user=user.username, lang=lang):
                    for event in events:
                        for dialog in (False, True):
                            page = self.detail(user, event, lang, dialog)
                            self.assertEqual((message in page, "7319" in page), (hidden, not hidden))
                            self.assertIn("register_exported", page)
                    texts = [row[DETAIL] for row in self.exported(user, lang) if row[4] == "Register"]
                    self.assertEqual(texts, [message if hidden else json.dumps(events[0].detail, ensure_ascii=False)] * 2)


class UnchangedTests(AuditLogIsolationTestCase):
    def test_events_of_other_modules_are_shown_to_everyone(self):
        events = [
            record("plan_item_created", actor=self.director, object_type="PlanItem", object_id="42", quarter="ربع مميّز"),
            record("evidence_uploaded", actor=self.director, object_type="EvidenceFile", object_id="7", original_filename="دليل مميّز.pdf"),
            record("login_failed", username="مجهول مميّز", reason="قفل مميّز"),
            AuditEvent.objects.get(event_code="register_opening_set"),
        ]
        for user in (self.sysadmin, self.other_head, self.director):
            exported = [row[DETAIL] for row in self.exported(user)]
            for event in events:
                with self.subTest(user=user.username, event=event.event_code):
                    page = self.detail(user, event)
                    self.assertNotIn(HIDDEN["ar"], page)
                    for key, value in event.detail.items():
                        self.assertIn(f"<bdi>{key}</bdi>", page)
                        self.assertIn(str(value), page)
                    self.assertIn(json.dumps(event.detail, ensure_ascii=False), exported)

    def test_reading_changes_no_stored_event_and_the_chain_verifies(self):
        before = {event.pk: (event.detail, event.entry_hash, event.prev_hash) for event in AuditEvent.objects.all()}
        for event in self.revealing:
            self.detail(self.sysadmin, event)
        self.exported(self.sysadmin)
        after = {event.pk: (event.detail, event.entry_hash, event.prev_hash) for event in AuditEvent.objects.filter(pk__in=before)}
        self.assertEqual(after, before)
        out = io.StringIO()
        call_command("check_audit_chain", stdout=out)
        self.assertIn("OK", out.getvalue())

    def test_export_queries_do_not_grow_with_rows(self):
        def queries():
            with CaptureQueriesContext(connection) as captured:
                self.exported(self.other_head)
            return len(captured)

        self.as_user(self.other_head)  # تفعيل المصادقة الثنائية خارج العدّ
        few = queries()
        for _ in range(30):
            entry = self.register([], no_file_reason="ورقي")
            self.close(entry)
        self.assertEqual(queries(), few)
