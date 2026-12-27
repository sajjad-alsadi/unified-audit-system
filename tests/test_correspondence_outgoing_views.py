"""شاشات الصادر الجاهز وتنبيهاته (docs/specs/correspondence.md §5 و§9 و§10 و§14)."""
import re
from datetime import timedelta
from unittest import mock

from django.db import connection, transaction
from django.test import skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Division, User
from apps.auditlog.models import AuditEvent
from apps.correspondence import files, outgoing
from apps.correspondence.models import (
    Classification,
    Entry,
    EntryFile,
    FileRole,
    Issuer,
    Kind,
    RegisterCounter,
    Status,
)
from apps.correspondence.numbering import today
from apps.notifications.models import EMAIL_EVENTS, Event, Notification
from tests.base import assert_rows_locked_before_first_event, enable_mfa, make_user
from tests.test_correspondence_files import PNG, TEST_CARD, note, upload
from tests.test_correspondence_outgoing import OutgoingTestCase, other_pdf, seen_now
from tests.test_correspondence_views import PageMixin

STALE = "تغيّر الكتاب بعد فتح الصفحة"
READS = ("correspondence_file_previewed", "correspondence_file_downloaded")
POST_ROUTES = ("draft_delete", "submit", "review", "return", "approve", "cancel", "signed_upload", "entry_reply")
# الإجراء في `can` ← مساره
ROUTES = {
    "edit": "ready_edit",
    "reply": "entry_reply",
    "preview": "letter_preview",
    "add_file": "file_upload",
    "delete": "draft_delete",
    "submit": "submit",
    "review": "review",
    "return": "return",
    "approve": "approve",
    "cancel": "cancel",
    "sign": "signed_upload",
    "reopen": "entry_reopen",
    "rearchive": "entry_rearchive",
    "reclassify": "entry_reclassify",
    "link": "entry_link",
    "refill": "letter_refill",
}


class OutgoingPageTestCase(PageMixin, OutgoingTestCase):
    def setUp(self):
        super().setUp()
        for user in self.users.values():
            enable_mfa(user)

    def page(self, user, entry, **extra):
        response = self.get(user, "entry_detail", entry.pk, **extra)
        self.assertEqual(response.status_code, 200)
        return response

    def fingerprint(self, user, entry):
        """البصمة كما وصلت إلى المتصفح في صفحة القيد."""
        found = set(re.findall(r'name="seen_fingerprint" value="(\w+)"', self.page(user, entry).content.decode()))
        self.assertEqual(len(found), 1)
        return found.pop()

    def messages(self, response):
        return " ".join(str(message) for message in response.context["messages"])

    def letter(self, actor=None, **fields):
        """كتاب مرتبط بالمهمة، فيراه فريقها ومسؤول شعبتها."""
        return self.create(actor or self.member_auditor, engagement=self.engagement, **fields)

    def form_data(self, **fields):
        data = {
            "issuer": "1",
            "addressee": "فروع الشركة",
            "subject": "طلب بيانات",
            "classification": "secret",
            "circulation_scope": "limited_distribution",
            "file": other_pdf(),
            "pan_attestation": "on",
            **fields,
        }
        return {name: value for name, value in data.items() if value is not None}

    def edit_data(self, entry, **fields):
        entry = self.fresh(entry)
        return {
            "issuer": str(entry.issuer),
            "addressee": entry.addressee,
            "subject": entry.subject,
            "seen_fingerprint": self.seen(entry),
            **fields,
        }


class ActionTests(OutgoingPageTestCase):
    routes = ROUTES
    # لا أرشيف في سنة القيد، وإجراءاه يختبرهما test_correspondence_archive؛ والمعاينة قبل الاعتماد وإعادة الملء للمحرَّر وحده
    never_offered = {"reopen", "rearchive", "preview", "refill"}
    state_count = 9

    def setUp(self):
        super().setUp()
        self.received = self.incoming(engagement=self.engagement, created_by=self.reviewer)  # يراه كل من يعدّ كتاباً هنا

    def states(self):
        """قيد لكل حالة، لمُعدّ من الفريق ثم للمدير نفسه."""
        yield "draft", self.letter()
        yield "draft by director", self.letter(self.director)
        yield "draft without original", self.unfit_draft()
        yield "pending", self.call("submit", self.letter(), actor=self.member_auditor)
        written = self.call("submit", self.letter(self.director), actor=self.director, reviewer=self.reviewer)
        yield "pending review", written
        reviewed = self.call("submit", self.letter(self.director), actor=self.director, reviewer=self.reviewer)
        yield "reviewed", self.call("review", reviewed, actor=self.reviewer)
        yield "approved", self.approve(self.call("submit", self.letter(), actor=self.member_auditor))
        issued = self.approve(self.call("submit", self.letter(), actor=self.member_auditor))
        self.sign(issued, self.member_auditor)
        yield "issued", issued
        cancelled = self.approve(self.call("submit", self.letter(), actor=self.member_auditor))
        yield "cancelled", self.call("cancel", cancelled, "لم يخرج", actor=self.director)

    def unfit_draft(self):
        """مسودة ينقصها أصلها، فلا تُقدَّم."""
        entry = self.letter()
        self.call("withdraw_file", self.original(entry), "خطأ", actor=self.member_auditor)
        return entry

    def payload(self, action, entry):
        seen = seen_now(entry)
        needs_reviewer = entry.participants.filter(user=self.director).exists()
        return {
            "edit": lambda: self.edit_data(entry, subject="بعد التعديل"),
            "add_file": lambda: {"file": note(), "pan_attestation": "on"},
            "delete": dict,
            "submit": lambda: {**seen, **({"reviewer": self.reviewer.pk} if needs_reviewer else {})},
            "review": lambda: seen,
            "return": lambda: {"reason": "سبب"},
            "approve": lambda: seen,
            "cancel": lambda: {"reason": "سبب"},
            "sign": lambda: {"file": other_pdf("signed.pdf"), "pan_attestation": "on", "match_attested": "on"},
            "reopen": lambda: {"reason": "سبب"},
            "rearchive": dict,
            "reclassify": lambda: {"classification": "top_secret", "circulation_scope": "limited_distribution"},
            "link": lambda: {"engagement": ""},
            "refill": lambda: seen,
            "reply": lambda: {"reply_to": self.received.pk, "seen_reply": seen["seen_reply"]},
        }[action]()

    def accepted(self, user, action, entry):
        """هل ينفّذه الخادم؟ يُتراجع عنه بعد الجواب، فيبقى القيد على حاله لما بعده."""
        with transaction.atomic():
            before = AuditEvent.objects.count()
            if action == "preview":
                response, success = self.get(user, self.routes[action], entry.pk), 200
            else:
                response, success = self.post(user, self.routes[action], entry.pk, data=self.payload(action, entry)), 302
            done = response.status_code == success and AuditEvent.objects.count() > before
            transaction.set_rollback(True)
        return done

    def rendered(self, html, action, entry):
        url = reverse(f"correspondence:{self.routes[action]}", args=[entry.pk])
        return f'href="{url}"' in html if action in ("edit", "preview") else f'action="{url}"' in html

    def test_rendered_actions_are_what_the_server_accepts(self):
        """كل إجراء ظاهر يقبله الخادم، وكل مخفي يرفضه، لكل دور يرى الكتاب وفي كل حالة."""
        make_user("untitled", "head", head_title="")
        users = (self.director, self.deputy, self.division_head, self.member_auditor, self.reviewer, User.objects.get(username="untitled"))
        enable_mfa(users[-1])
        seen_by, offered = {}, set()
        for state, entry in self.states():
            for user in users:
                response = self.get(user, "entry_detail", entry.pk)
                if response.status_code == 404:
                    continue
                seen_by.setdefault(user.username, set()).add(state)
                html, can = response.content.decode(), response.context["can"]
                self.assertEqual(set(can), set(self.routes))
                for action in self.routes:
                    with self.subTest(state=state, user=user.username, action=action):
                        shown = self.rendered(html, action, entry)
                        self.assertEqual(shown, bool(can[action]))
                        self.assertEqual(shown, self.accepted(user, action, entry))
                        if shown:
                            offered.add(action)
        self.assertEqual(offered, set(self.routes) - self.never_offered)
        for name in ("director", "deputy", "division_head", "member_auditor", "untitled"):
            self.assertEqual(len(seen_by[name]), self.state_count, name)
        self.assertEqual(seen_by["reviewer"], {"pending review", "reviewed"})

    def test_withdraw_is_offered_where_the_server_accepts_it(self):
        for state, entry in self.states():
            for user in (self.director, self.member_auditor, self.division_head):
                html = self.page(user, entry).content.decode()
                for row in files.active_files(entry):
                    with self.subTest(state=state, user=user.username, role=row.role):
                        shown = f'action="{reverse("correspondence:file_withdraw", args=[row.pk])}"' in html
                        with transaction.atomic():
                            self.post(user, "file_withdraw", row.pk, data={"reason": "سبب"})
                            done = hasattr(EntryFile.objects.get(pk=row.pk), "withdrawal")
                            transaction.set_rollback(True)
                        self.assertEqual(shown, done)

    def test_each_state_has_one_primary_action_at_most(self):
        for state, entry in self.states():
            for user in (self.director, self.deputy, self.member_auditor):
                with self.subTest(state=state, user=user.username):
                    html = self.page(user, entry).content.decode()
                    head = html.split('class="uas-head__actions"')[1].split('class="uas-meta"')[0]
                    head = re.sub(r'<details class="uas-menu">(.*?</summary>)\s*<div>.*?</div>\s*</details>', r"\1", head, flags=re.S)
                    self.assertLessEqual(len(re.findall(r'data-variant="primary"', head)), 1)

    def test_posting_a_hidden_action_is_refused(self):
        pending = self.call("submit", self.letter(), actor=self.member_auditor)
        for user, name, data in (
            (self.member_auditor, "approve", seen_now(pending)),
            (self.member_auditor, "review", seen_now(pending)),
            (self.member_auditor, "return", {"reason": "سبب"}),
            (self.division_head, "approve", seen_now(pending)),
            (self.member_auditor, "cancel", {"reason": "سبب"}),
            (self.division_head, "draft_delete", {}),
            (self.division_head, "signed_upload", {"file": other_pdf(), "pan_attestation": "on", "match_attested": "on"}),
        ):
            with self.subTest(user=user.username, name=name):
                self.assertEqual(self.post(user, name, pending.pk, data=data).status_code, 403)
        self.assertEqual(self.fresh(pending).status, Status.PENDING)

    def test_outsiders_get_404_and_no_permission_gets_403(self):
        entry = self.create()
        for name in POST_ROUTES:
            with self.subTest(name):
                self.assertEqual(self.post(self.other_head, name, entry.pk, data={"reason": "س"}).status_code, 404)
                self.assertEqual(self.post(self.viewer, name, entry.pk).status_code, 403)
                self.assertEqual(self.get(self.director, name, entry.pk).status_code, 405)
        self.assertEqual(self.get(self.other_head, "ready_edit", entry.pk).status_code, 404)
        self.assertEqual(self.post(self.other_head, "ready_edit", entry.pk).status_code, 404)

    def test_letter_routes_do_not_serve_incoming_or_report_entries(self):
        incoming, report = self.incoming(), self.report_entry(status=Status.PENDING)
        for entry in (incoming, report):
            for name in ("ready_edit", *POST_ROUTES):
                if entry is report and name == "signed_upload":
                    continue
                with self.subTest(kind=entry.kind, name=name):
                    data = {
                        "reason": "سبب", **seen_now(entry),
                        "file": other_pdf(), "pan_attestation": "on", "match_attested": "on",
                    }
                    self.assertEqual(self.post(self.director, name, entry.pk, data=data).status_code, 404)
        self.assertEqual(self.get(self.director, "ready_edit", report.pk).status_code, 404)

    def test_read_only_reader_sees_no_action_bar(self):
        entry = self.approve(self.call("submit", self.letter(), actor=self.member_auditor))
        html = self.page(self.division_head, entry).content.decode()
        self.assertNotIn("uas-disclose", html)


class ApprovalReasonTests(OutgoingPageTestCase):
    def problem(self, user, entry):
        return self.page(user, entry).context["approval_problem"]

    def test_reason_is_shown_to_who_expects_to_approve(self):
        own = self.pending(self.director, self.deputy, engagement=self.engagement)
        self.assertIn("قبل أن يراجعه غيرك", self.problem(self.director, own))
        self.assertContains(self.page(self.director, own), "قبل أن يراجعه غيرك")
        self.assertIsNone(self.problem(self.deputy, own))
        by_deputy = self.pending(self.deputy, engagement=self.engagement)
        self.assertIn("يعتمده مدير القسم", self.problem(self.deputy, by_deputy))
        untitled = make_user("untitled", "head", head_title="")
        self.assertIn("غير محددة", self.problem(untitled, by_deputy))
        for user in (self.division_head, self.member_auditor):
            self.assertIsNone(self.problem(user, by_deputy))  # لا يعتمد أصلاً، فلا يُذكر له سبب

    def test_no_reason_outside_pending(self):
        for entry in (self.create(), self.approved(), self.issued()):
            self.assertIsNone(self.problem(self.deputy, entry))

    def test_missing_opening_number_hides_approval_and_says_why(self):
        entry = self.pending()
        RegisterCounter.objects.all().delete()
        response = self.page(self.director, entry)
        self.assertFalse(response.context["can"]["approve"])
        self.assertContains(response, "رقم افتتاح")
        self.post(self.director, "approve", entry.pk, data=seen_now(entry))
        self.assertEqual(self.fresh(entry).status, Status.PENDING)

    def test_draft_that_cannot_be_submitted_says_why(self):
        entry = self.create(issuer=Issuer.FINANCIAL)
        User.objects.filter(pk=self.other_head.pk).update(is_active=False)
        response = self.page(self.preparer, entry)
        self.assertFalse(response.context["can"]["submit"])
        self.assertContains(response, "لا يوجد حساب فعّال يوقّع باسم هذا المُصدِر")

    def test_director_draft_without_any_reviewer_says_why(self):
        entry = self.create(self.director)
        User.objects.exclude(pk=self.director.pk).update(is_active=False)
        response = self.page(self.director, entry)
        self.assertFalse(response.context["can"]["submit"])
        self.assertContains(response, "لا يوجد من يراجع")


class StalePageTests(OutgoingPageTestCase):
    def test_stale_page_cannot_submit_review_or_approve(self):
        draft = self.create()
        waiting = self.pending(self.director, self.deputy)
        ready = self.pending(self.member_auditor, engagement=self.engagement)
        for name, user, entry in (("submit", self.preparer, draft), ("review", self.deputy, waiting), ("approve", self.director, ready)):
            seen = self.fingerprint(user, entry)
            # يتغير المحتوى ثم يعود إلى الحالة نفسها، فلا يمنعه إلا اختلاف البصمة
            before = self.fresh(entry)
            Entry.objects.filter(pk=entry.pk).update(subject="موضوع أحدث")
            for posted in (seen, "", None):
                with self.subTest(name=name, posted=posted):
                    data = {} if posted is None else {**seen_now(entry), "seen_fingerprint": posted}
                    events = AuditEvent.objects.count()
                    response = self.post(user, name, entry.pk, data=data, follow=True)
                    self.assertIn(STALE, self.messages(response))
                    self.assertContains(response, "موضوع أحدث")
                    self.assertEqual((self.fresh(entry).status, AuditEvent.objects.count()), (before.status, events))
                    self.assertIsNone(self.fresh(entry).reviewed_by)
            with self.subTest(name=name, posted="current"):
                self.post(user, name, entry.pk, data={**seen_now(entry), "seen_fingerprint": self.fingerprint(user, entry)})
                self.assertNotEqual((self.fresh(entry).status, self.fresh(entry).reviewed_by), (before.status, None))

    def test_file_replaced_while_the_page_is_built_is_not_approved_unseen(self):
        """البصمة تُحسب قبل قراءة الملفات: ما استُبدل بينهما ظهر للمستخدم أو أبطل بصمته، ولا يُعتمد ملف لم يُعرض."""
        entry = self.pending()
        real, swapped = outgoing.content_fingerprint, []

        def swap_after(target):
            value = real(target)
            if not swapped:
                swapped.append(True)
                row = files.active_files(entry).get()
                EntryFile.objects.create(
                    entry=entry, role=FileRole.ATTACHMENT, original_filename="late.pdf", file=row.file.name,
                    sha256="0" * 64, size_bytes=1, uploaded_by=self.preparer,
                )
            return value

        with mock.patch("apps.correspondence.outgoing.content_fingerprint", side_effect=swap_after):
            response = self.page(self.director, entry)
        self.assertContains(response, "late.pdf")
        response = self.post(self.director, "approve", entry.pk, data={"seen_fingerprint": response.context["fingerprint"], "seen_reply": response.context["reply_seen"]}, follow=True)
        self.assertIn(STALE, self.messages(response))

    def test_stale_edit_keeps_the_text_and_shows_the_current_content(self):
        entry = self.create()
        form = self.get(self.preparer, "ready_edit", entry.pk).context["form"]
        old = form["seen_fingerprint"].value()
        self.assertEqual(old, self.seen(entry))
        self.update(entry, subject="موضوع كتبه غيري", addressee="جهة أحدث")
        for seen in (old, ""):
            with self.subTest(seen=seen):
                response = self.post(
                    self.preparer, "ready_edit", entry.pk, data=self.edit_data(entry, subject="ما كتبته أنا", seen_fingerprint=seen)
                )
                self.assertEqual(response.status_code, 200)
                for text in (STALE, "ما كتبته أنا", "موضوع كتبه غيري", "جهة أحدث", "letter.pdf"):
                    self.assertContains(response, text)
                self.assertEqual(self.fresh(entry).subject, "موضوع كتبه غيري")
        # بعد أن عُرض المحتوى الحالي يحمل النموذج بصمته، فالحفظ التالي مقصود
        seen = response.context["form"]["seen_fingerprint"].value()
        self.assertContains(response, f'value="{seen}"')
        response = self.post(self.preparer, "ready_edit", entry.pk, data=self.edit_data(entry, subject="ما كتبته أنا", seen_fingerprint=seen))
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertEqual(self.fresh(entry).subject, "ما كتبته أنا")

    def test_replacement_with_the_same_name_is_told_apart(self):
        for editor in ({}, {"HTTP_X_UAS_EDITOR": "1"}):
            with self.subTest(editor=bool(editor)):
                entry = self.create()
                old = files.active_files(entry).get()
                form = self.get(self.preparer, "ready_edit", entry.pk, **editor).context["form"]
                opened = {name: form[name].value() for name in ("seen_fingerprint", "seen_files")}
                self.post(
                    self.director, "ready_edit", entry.pk,
                    data=self.edit_data(entry, file=other_pdf(old.original_filename), pan_attestation="on"),
                )
                new = files.active_files(entry).get()
                self.assertEqual((new.original_filename, new.pk == old.pk), (old.original_filename, False))
                response = self.post(self.preparer, "ready_edit", entry.pk, data=self.edit_data(entry, **opened), **editor)
                card = response.content.decode().split("المحتوى الحالي</h2>")[1].split("</dl>")[0]
                self.assertIn("أُضيف بعد فتح الصفحة", card)
                self.assertIn("سُحب ملف كان في الكتاب", card)
                self.assertIn(self.director.full_name or self.director.username, card)
                self.assertIn(f"{timezone.localtime(new.uploaded_at):%Y/%m/%d %H:%M}", card)
                self.assertIn(reverse("correspondence:file_download", args=[new.pk]), card)
                self.assertIn(reverse("correspondence:file_preview", args=[new.pk]), card)
                self.assertNotIn(str(old.pk), card)
                # ما عُرض صار معروفاً: رفض تالٍ لسبب آخر لا يصفه بالجديد
                self.assertEqual(response.context["form"]["seen_files"].value(), str(new.pk))

    def test_unchanged_file_is_not_called_new(self):
        entry = self.create()
        opened = self.get(self.preparer, "ready_edit", entry.pk).context["form"]
        data = self.edit_data(entry, seen_fingerprint=opened["seen_fingerprint"].value(), seen_files=opened["seen_files"].value())
        self.update(entry, subject="موضوع كتبه غيري")
        response = self.post(self.preparer, "ready_edit", entry.pk, data=data)
        self.assertContains(response, "المحتوى الحالي")
        self.assertNotContains(response, "أُضيف بعد فتح الصفحة")
        self.assertNotContains(response, "سُحب ملف كان في الكتاب")

    def test_invalid_form_keeps_the_fingerprint_it_was_opened_with(self):
        entry = self.create()
        old = self.seen(entry)
        self.update(entry, subject="موضوع كتبه غيري")
        response = self.post(self.preparer, "ready_edit", entry.pk, data=self.edit_data(entry, subject="", seen_fingerprint=old))
        self.assertEqual(response.context["form"]["seen_fingerprint"].value(), old)

    def test_edit_after_approval_keeps_the_text_and_says_why(self):
        entry = self.pending()
        data = self.edit_data(entry, subject="ما كتبته أنا")
        self.approve(entry)
        response = self.post(self.preparer, "ready_edit", entry.pk, data=data)
        self.assertContains(response, "اعتُمد هذا الكتاب وأخذ رقمه")
        self.assertContains(response, "ما كتبته أنا")
        response = self.get(self.preparer, "ready_edit", entry.pk)
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))


class ReadyFormTests(OutgoingPageTestCase):
    def test_create_opens_the_draft(self):
        response = self.post(self.member_auditor, "ready_create", data=self.form_data(engagement=str(self.engagement.pk)), follow=True)
        entry = Entry.objects.get()
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertEqual((entry.kind, entry.status, entry.signatory, entry.engagement), (Kind.READY, Status.DRAFT, self.director, self.engagement))
        self.assertEqual(self.participants(entry), {self.member_auditor})
        self.assertContains(response, "letter.pdf")

    def test_create_needs_the_permission(self):
        for user in (self.viewer, self.sysadmin, self.auditee):
            with self.subTest(user=user.username):
                self.assertEqual(self.get(user, "ready_create").status_code, 403)
                self.assertEqual(self.post(user, "ready_create", data=self.form_data()).status_code, 403)
        self.assertContains(self.get(self.preparer, "entry_list"), reverse("correspondence:ready_create"))

    def test_errors_name_their_field_and_keep_the_text(self):
        for fields, field in (
            ({"file": None}, "file"),
            ({"pan_attestation": None}, "pan_attestation"),
            ({"addressee": " "}, "addressee"),
            ({"subject": ""}, "subject"),
            ({"addressee": f"بطاقة {TEST_CARD}"}, "addressee"),
            ({"file": upload("scan.png", PNG, "image/png")}, "file"),
            ({"file": upload("bad.exe", b"MZ")}, "file"),
            ({"signatory": str(self.signatory.pk)}, "signatory"),
        ):
            with self.subTest(field=field, fields=str(fields)):
                response = self.post(self.preparer, "ready_create", data=self.form_data(**{"addressee": "جهة مكتوبة", **fields}))
                self.assertEqual(set(response.context["form"].errors), {field})
                if field != "addressee":
                    self.assertContains(response, "جهة مكتوبة")
        self.assertFalse(Entry.objects.exists())
        self.assertFalse(self.stored())

    def test_refused_file_in_the_dialog_keeps_the_chosen_file(self):
        data = self.form_data(file=upload("scan.png", PNG, "image/png"))
        response = self.post(self.preparer, "ready_create", data=data, HTTP_X_UAS_EDITOR="1")
        self.assertIn("PDF", response.json()["error"])

    def test_size_is_capped_like_the_incoming_form(self):
        self.assertContains(self.get(self.preparer, "ready_create"), f'data-max-bytes="{50 * 1024 * 1024}"')
        data = self.form_data()
        with mock.patch("apps.correspondence.forms.MAX_TOTAL_BYTES", data["file"].size - 1):
            response = self.post(self.preparer, "ready_create", data=data)
        self.assertEqual(set(response.context["form"].errors), {"file"})
        self.assertFalse(Entry.objects.exists())

    def test_size_message_follows_the_page_language(self):
        url = reverse("correspondence:ready_create")
        for prefix, text in (("", "حجم الملف يتجاوز الحد الأقصى (50 ميجابايت)"), ("/en", "The file exceeds the maximum size of 50 MB")):
            with self.subTest(prefix=prefix):
                self.assertContains(self.as_user(self.preparer).get(prefix + url), f'data-size-error="{text}')
                with mock.patch("apps.correspondence.forms.MAX_TOTAL_BYTES", 10):
                    response = self.as_user(self.preparer).post(prefix + url, self.form_data())
                self.assertIn(text, response.context["form"].errors["file"][0])

    def test_subject_and_addressee_are_one_line(self):
        self.post(self.preparer, "ready_create", data=self.form_data(subject="طلب\r\n\r\nبيانات", addressee="فروع\nالشركة"))
        entry = Entry.objects.get()
        self.assertEqual((entry.subject, entry.addressee), ("طلب بيانات", "فروع الشركة"))

    def test_closed_uploads_stop_creation_but_not_editing_text(self):
        entry = self.create()
        with self.settings(CORRESPONDENCE_UPLOADS_UNTIL=today() - timedelta(days=1)):
            self.assertNotContains(self.get(self.preparer, "entry_list"), reverse("correspondence:ready_create"))
            response = self.as_user(self.preparer).get(reverse("correspondence:ready_create"), follow=True)
            self.assertIn("متوقف", self.messages(response))
            self.assertNotIn("file", self.get(self.preparer, "ready_edit", entry.pk).context["form"].fields)
            self.post(self.preparer, "ready_edit", entry.pk, data=self.edit_data(entry, subject="نص مصحَّح"))
        self.assertEqual(self.fresh(entry).subject, "نص مصحَّح")

    def test_engagement_choices_follow_scope(self):
        outside = self.make_engagement(Division.FINANCIAL_AUDIT)
        form = self.get(self.member_auditor, "ready_create").context["form"]
        self.assertEqual(list(form.fields["engagement"].queryset), [self.engagement])
        response = self.post(self.member_auditor, "ready_create", data=self.form_data(engagement=str(outside.pk)))
        self.assertIn("engagement", response.context["form"].errors)

    def test_signatory_is_chosen_when_the_issuer_has_several(self):
        second = make_user("second_it", "supervisor", division=Division.IT_PAYMENT_SYSTEMS)
        form = self.get(self.preparer, "ready_create").context["form"]
        groups = {str(label): options for label, options in form.fields["signatory"].choices if isinstance(options, (list, tuple))}
        self.assertEqual(len(groups[str(Issuer.IT.label)]), 2)
        self.assertNotIn(self.preparer.full_name, str(groups))
        self.post(self.preparer, "ready_create", data=self.form_data(issuer="6", signatory=str(second.pk)))
        self.assertEqual(Entry.objects.get().signatory, second)
        self.assertEqual(self.get(self.preparer, "ready_edit", Entry.objects.get().pk).context["form"]["signatory"].value(), second.pk)

    def test_changing_the_issuer_takes_its_only_signatory(self):
        entry = self.create()
        form = self.get(self.preparer, "ready_edit", entry.pk).context["form"]
        self.assertIsNone(form["signatory"].value())
        self.post(self.preparer, "ready_edit", entry.pk, data=self.edit_data(entry, issuer="4"))
        self.assertEqual(self.fresh(entry).signatory, self.signatory)

    def test_edit_replaces_the_file_and_leaves_classification(self):
        entry = self.create()
        form = self.get(self.preparer, "ready_edit", entry.pk).context["form"]
        for field in ("classification", "circulation_scope", "engagement"):
            self.assertNotIn(field, form.fields)
        old = self.original(entry)
        data = self.edit_data(entry, file=other_pdf("newer.pdf"))
        response = self.post(self.preparer, "ready_edit", entry.pk, data=data)
        self.assertEqual(set(response.context["form"].errors), {"pan_attestation"})
        data["file"] = other_pdf("newer.pdf")
        self.post(self.preparer, "ready_edit", entry.pk, data={**data, "pan_attestation": "on"})
        self.assertNotEqual(self.original(entry), old)
        self.assertEqual(self.original(entry).original_filename, "newer.pdf")

    def test_editing_a_pending_letter_warns_then_returns_it_to_draft(self):
        entry = self.pending()
        self.assertContains(self.get(self.preparer, "ready_edit", entry.pk), "يعيد الكتاب إلى مسودة")
        self.assertNotContains(self.get(self.preparer, "ready_edit", self.create().pk), "يعيد الكتاب إلى مسودة")
        self.post(self.preparer, "ready_edit", entry.pk, data=self.edit_data(entry, subject="بعد التعديل"))
        self.assertUnreviewedDraft(entry)


class LetterCycleTests(OutgoingPageTestCase):
    def act(self, user, name, entry, follow=True, **data):
        return self.post(user, name, entry.pk, data={**seen_now(entry), "seen_fingerprint": self.fingerprint(user, entry), **data}, follow=follow)

    def test_full_cycle_through_the_pages(self):
        entry = self.create()
        self.act(self.preparer, "submit", entry)
        self.assertEqual(self.fresh(entry).status, Status.PENDING)
        response = self.act(self.director, "approve", entry)
        self.assertIn("4/1/40", self.messages(response))
        response = self.post(
            self.preparer, "signed_upload", entry.pk, follow=True,
            data={"file": upload("scan.png", PNG, "image/png"), "pan_attestation": "on", "match_attested": "on"},
        )
        self.assertEqual(self.fresh(entry).status, Status.ISSUED)
        self.assertContains(response, "النسخة الموقّعة")

    def test_number_and_date_stand_out_until_the_signed_copy(self):
        entry = self.approved()
        block = '<div class="uas-kpis"'
        html = self.page(self.preparer, entry).content.decode()
        shown = html.split(block)[1].split('class="uas-facts')[0]
        self.assertIn('<bdi dir="ltr">4/1/40</bdi>', shown)
        self.assertIn(f'<bdi dir="ltr">{today():%Y/%m/%d}</bdi>', shown)
        self.sign(entry)
        self.assertNotIn(block, self.page(self.preparer, entry).content.decode())
        self.assertNotIn(block, self.page(self.preparer, self.create()).content.decode())

    def test_reviewer_is_asked_for_only_when_the_director_took_part(self):
        self.assertIsNone(self.page(self.preparer, self.create()).context["submit_form"])
        entry = self.create(self.director)
        form = self.page(self.director, entry).context["submit_form"]
        self.assertEqual(set(form.fields["reviewer"].queryset), set(outgoing.eligible_reviewers(entry)))
        response = self.act(self.director, "submit", entry)
        self.assertIn("اختر من يراجعه", self.messages(response))
        response = self.act(self.director, "submit", entry, reviewer=str(self.preparer.pk))
        self.assertEqual(self.fresh(entry).status, Status.DRAFT)
        self.act(self.director, "submit", entry, reviewer="not-a-uuid")
        self.assertEqual(self.fresh(entry).status, Status.DRAFT)
        self.act(self.director, "submit", entry, reviewer=str(self.reviewer.pk))
        self.assertEqual(self.fresh(entry).review_requested_from, self.reviewer)
        self.act(self.reviewer, "review", entry)
        self.assertEqual(self.fresh(entry).reviewed_by, self.reviewer)
        self.act(self.director, "approve", entry)
        self.assertEqual(self.fresh(entry).reference, "4/1/40")

    def test_return_and_cancel_need_a_reason_and_show_it(self):
        entry = self.pending()
        self.post(self.director, "return", entry.pk, data={"reason": " "})
        self.assertEqual(self.fresh(entry).status, Status.PENDING)
        self.post(self.director, "return", entry.pk, data={"reason": "صحّح الجهة"})
        self.assertContains(self.page(self.preparer, entry), "صحّح الجهة")
        approved = self.approved()
        self.post(self.director, "cancel", approved.pk, data={"reason": ""})
        self.assertEqual(self.fresh(approved).status, Status.APPROVED)
        self.post(self.director, "cancel", approved.pk, data={"reason": "لم يخرج"})
        self.assertContains(self.page(self.preparer, approved), "لم يخرج")

    def test_deleting_a_draft_goes_back_to_the_list(self):
        entry = self.create()
        self.assertRedirects(self.post(self.preparer, "draft_delete", entry.pk), reverse("correspondence:entry_list"))
        self.assertEqual(self.get(self.preparer, "entry_detail", entry.pk).status_code, 404)

    def test_attachments_use_the_shared_file_routes(self):
        entry = self.pending()
        self.assertContains(self.page(self.preparer, entry), "يعيد الكتاب إلى مسودة")
        self.post(self.preparer, "file_upload", entry.pk, data={"file": note(), "pan_attestation": "on"})
        row = files.active_files(entry, FileRole.ATTACHMENT).get()
        self.assertUnreviewedDraft(entry)
        self.assertNotContains(self.page(self.preparer, entry), 'name="no_file_reason"')
        self.post(self.preparer, "file_withdraw", row.pk, data={"reason": "رُفع بالخطأ"})
        self.assertFalse(files.active_files(entry, FileRole.ATTACHMENT).exists())

    def test_signed_copy_needs_both_statements(self):
        entry = self.approved()
        for missing in ("pan_attestation", "match_attested"):
            with self.subTest(missing):
                data = {"file": other_pdf("signed.pdf"), "pan_attestation": "on", "match_attested": "on"}
                del data[missing]
                self.post(self.preparer, "signed_upload", entry.pk, data=data)
                self.assertEqual(self.fresh(entry).status, Status.APPROVED)

    def test_refused_upload_names_each_field(self):
        entry = self.approved()
        for name, user, labels in (
            ("signed_upload", self.preparer, ("النسخة الموقّعة", "أقرّ بأن النسخة مطابقة للأصل المعتمد", "أقرّ بأن الملفات خالية")),
            ("file_upload", self.preparer, ("الملف:", "أقرّ بأن الملفات خالية")),
        ):
            with self.subTest(name):
                shown = self.messages(self.post(user, name, entry.pk, data={}, follow=True))
                self.assertEqual(shown.count(": هذا الحقل مطلوب."), len(labels))
                for label in labels:
                    self.assertIn(label, shown)

    def test_signed_copy_of_a_report_names_its_version(self):
        entry = self.report_entry()
        self.version(entry.report, 1)
        latest = self.version(entry.report, 2)
        draft = self.version(entry.report, 3, is_watermarked=True)
        response = self.page(self.director, entry)
        self.assertEqual({action for action, allowed in response.context["can"].items() if allowed}, {"sign", "reclassify"})
        form = response.context["signed_form"]
        self.assertNotIn(draft, form.fields["report_version"].queryset)
        self.assertEqual(form["report_version"].value(), latest.pk)
        data = {"file": other_pdf("signed.pdf"), "pan_attestation": "on", "match_attested": "on"}
        self.post(self.director, "signed_upload", entry.pk, data=data)
        self.assertEqual(self.fresh(entry).status, Status.APPROVED)
        self.post(self.director, "signed_upload", entry.pk, data={**data, "file": other_pdf("signed.pdf"), "report_version": str(latest.pk)})
        self.assertEqual(files.active_files(entry, FileRole.SIGNED).get().report_version, latest)

    def test_top_secret_title_and_breadcrumb_reveal_nothing(self):
        entry = self.create(classification=Classification.TOP_SECRET, subject="موضوع حساس", addressee="جهة حساسة")
        for name in ("entry_detail", "ready_edit"):
            html = self.get(self.preparer, name, entry.pk).content.decode()
            head = html.split("</head>")[0] + html.split('id="uas-crumbs"')[1].split("</nav>")[0] + html.split("<h1>")[1].split("</h1>")[0]
            with self.subTest(name):
                self.assertNotIn("حساس", head)

    def test_ar_and_en_routes(self):
        entry = self.create()
        for name, args, arabic, english in (
            ("ready_create", (), "كتاب صادر جاهز", "Ready outgoing letter"),
            ("ready_edit", (entry.pk,), "تعديل الكتاب الصادر", "Edit outgoing letter"),
            ("entry_detail", (entry.pk,), "تقديم للاعتماد", "Submit for approval"),
        ):
            url = reverse(f"correspondence:{name}", args=args)
            with self.subTest(name):
                self.assertContains(self.as_user(self.preparer).get(url), arabic)
                self.assertContains(self.as_user(self.preparer).get(f"/en{url}"), english)
        for name in POST_ROUTES:
            url = reverse(f"correspondence:{name}", args=[entry.pk])
            self.assertEqual(self.as_user(self.preparer).get(f"/en{url}").status_code, 405)
        self.as_user(self.preparer).post(f"/en{reverse('correspondence:submit', args=[entry.pk])}", seen_now(entry))
        self.assertEqual(self.fresh(entry).status, Status.PENDING)


class NotificationTests(OutgoingPageTestCase):
    def notified(self, event, entry=None):
        rows = Notification.objects.filter(event_code=event, target_type="correspondence")
        rows = rows if entry is None else rows.filter(target_id=str(entry.pk))
        return sorted(row.recipient.username for row in rows)

    def test_events_stay_inside_the_system(self):
        for event in (Event.CORRESPONDENCE_PENDING, Event.CORRESPONDENCE_DECIDED):
            self.assertNotIn(event, EMAIL_EVENTS)
            self.assertContains(self.as_user(self.preparer).get(reverse("accounts:profile")), f'value="{event}"')

    def test_pending_goes_to_whoever_may_approve(self):
        make_user("untitled", "head", head_title="")
        self.assertEqual(self.notified(Event.CORRESPONDENCE_PENDING, self.pending()), ["deputy", "director"])
        # المعاون شارك فيه فلا يعتمده
        self.assertEqual(self.notified(Event.CORRESPONDENCE_PENDING, self.pending(self.deputy)), ["director"])

    def test_actor_is_never_notified(self):
        entry = self.create()
        self.call("submit", entry, actor=self.deputy)
        self.assertEqual(self.notified(Event.CORRESPONDENCE_PENDING, entry), ["director"])
        self.approve(entry, self.deputy)
        self.assertEqual(self.notified(Event.CORRESPONDENCE_DECIDED, entry), ["preparer"])
        own = self.pending(self.director, self.deputy)
        self.call("return_to_draft", own, "سبب", actor=self.director)
        self.assertEqual(self.notified(Event.CORRESPONDENCE_DECIDED, own), [])

    def test_requested_reviewer_then_approvers(self):
        entry = self.pending(self.director, self.reviewer)
        self.assertEqual(self.notified(Event.CORRESPONDENCE_PENDING, entry), ["reviewer"])
        self.call("review", entry, actor=self.reviewer)
        self.assertEqual(self.notified(Event.CORRESPONDENCE_PENDING, entry), ["deputy", "director", "reviewer"])

    def test_preparers_hear_of_return_and_approval_each_time(self):
        entry = self.create(self.member_auditor, engagement=self.engagement)
        self.update(entry, self.division_head, subject="بعد التعديل")
        for _round in range(2):
            self.call("submit", entry, actor=self.member_auditor)
            self.call("return_to_draft", entry, "سبب", actor=self.director)
        self.assertEqual(self.notified(Event.CORRESPONDENCE_DECIDED, entry), ["division_head"] * 2 + ["member_auditor"] * 2)
        self.call("submit", entry, actor=self.member_auditor)
        self.approve(entry)
        self.assertEqual(self.notified(Event.CORRESPONDENCE_DECIDED, entry).count("member_auditor"), 3)

    def test_recipient_can_open_the_entry(self):
        entry = self.create()
        User.objects.filter(pk=self.preparer.pk).update(role=self.viewer.role)
        entry = self.call("submit", entry, actor=self.deputy)
        self.approve(entry)
        self.assertEqual(self.notified(Event.CORRESPONDENCE_DECIDED, entry), [])
        letter = self.pending(self.director, self.reviewer)
        response = self.as_user(self.reviewer).get(reverse("notifications:list"))
        url = reverse("correspondence:entry_detail", args=[letter.pk])
        self.assertContains(response, url)
        self.assertEqual(self.as_user(self.reviewer).get(url).status_code, 200)

    def test_notice_of_an_entry_that_left_the_scope_disappears(self):
        entry = self.pending(self.director, self.reviewer)
        self.call("return_to_draft", entry, "سبب", actor=self.director)
        self.assertNotContains(self.as_user(self.reviewer).get(reverse("notifications:list")), str(entry.pk))
        self.assertEqual(self.get(self.reviewer, "entry_detail", entry.pk).status_code, 404)

    def test_notification_carries_no_subject_or_party(self):
        for classification in (Classification.SECRET, Classification.TOP_SECRET):
            entry = self.pending(classification=classification, subject="موضوع حساس", addressee="جهة حساسة")
            self.approve(entry)
        for user in (self.director, self.deputy, self.preparer):
            self.assertNotContains(self.as_user(user).get(reverse("notifications:list")), "حساس")
        for row in Notification.objects.values():
            self.assertNotIn("حساس", str(row))

    def test_failed_notification_rolls_the_action_back(self):
        entry = self.create()
        with mock.patch("apps.notifications.service.notify", side_effect=RuntimeError("down")), self.assertRaises(RuntimeError):
            self.call("submit", entry)
        self.assertEqual(self.fresh(entry).status, Status.DRAFT)

    @skipUnlessDBFeature("has_select_for_update")
    def test_notifying_takes_no_row_lock_after_the_first_event(self):
        entry = self.create()
        for name, actor, args in (("submit", self.preparer, ()), ("return_to_draft", self.director, ("سبب",)), ("submit", self.preparer, ()), ("approve", self.director, ())):
            with self.subTest(name), CaptureQueriesContext(connection) as captured:
                self.call(name, entry, *args, actor=actor)
            assert_rows_locked_before_first_event(self, captured)
