"""ربط الرد بوارده وإغلاقه عند صدوره (docs/specs/correspondence.md §5.1 و§8.2 و§10 و§14، والمعياران 7 و9)."""
import json
import re
import uuid
from datetime import timedelta
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.http import Http404
from django.test import skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Division, User
from apps.auditlog.models import AuditEvent
from apps.correspondence import entries, incoming, outgoing
from apps.correspondence.models import Circulation, Classification, Direction, Entry, Kind, Status
from apps.correspondence.numbering import set_opening_number, today
from tests.base import assert_rows_locked_before_first_event
from tests.test_correspondence_auditlog import DETAIL, HIDDEN, OBJECT_ID, AuditLogIsolationTestCase
from tests.test_correspondence_engagement_letters import EngagementLetterTestCase
from tests.test_correspondence_files import upload
from tests.test_correspondence_incoming import IP, IncomingTestCase
from tests.test_correspondence_referrals import ReferralMixin

REASON = "صدر رد نهائي"
PREFIXES = ("", "/en")
LINKED = {"": "القيود المرتبطة", "/en": "Linked entries"}


class ReplyMixin:
    data = IncomingTestCase.data

    def setUp(self):
        super().setUp()
        set_opening_number(Direction.INCOMING, 17, actor=self.director, ip=IP)

    def received(self, actor=None, **fields):
        """وارد سجّله الموظف نفسه، فيراه بصفته الشخصية."""
        return incoming.register_incoming(self.data(**fields), [upload()], actor=actor or self.preparer, ip=IP, pan_attestation=True)

    def reply(self, entry, received, closes=True, *, actor=None, seen=None):
        actor = User.objects.get(pk=(actor or self.preparer).pk)
        seen = outgoing.reply_token(self.fresh(entry)) if seen is None else seen
        return outgoing.set_reply(entry.pk, received and received.pk, closes, seen_reply=seen, actor=actor, ip=IP)

    def close(self, entry, reason="انتهى", actor=None):
        return incoming.close_incoming(entry.pk, reason, actor=actor or self.director, ip=IP)

    def raise_level(self, entry, classification=Classification.TOP_SECRET):
        return entries.reclassify(entry.pk, classification, Circulation.LIMITED, actor=self.director, ip=IP)

    def events(self, code):
        return AuditEvent.objects.filter(event_code=code).order_by("created_at")


class ReplyTestCase(ReplyMixin, ReferralMixin, EngagementLetterTestCase):
    assertRefused = EngagementLetterTestCase.assertRefused  # لا مساعد الإحالة


class ModelTests(ReplyTestCase):
    def test_reply_is_an_outgoing_letter_and_only_an_incoming_is_closed_by_one(self):
        received, letter = self.received(), self.create()
        report = Entry(direction=Direction.OUTGOING, kind=Kind.REPORT, status=Status.DRAFT, issuer=1, created_by=self.director)
        for name, entry, values in (
            ("وارد يرد", self.received(), {"reply_to": received}),
            ("تقرير يرد", report, {"reply_to": received}),
            ("صادر يُغلق", self.create(), {"closed_by_reply": letter}),
        ):
            for field, value in values.items():
                setattr(entry, field, value)
            with self.subTest(name), self.assertRaises((IntegrityError, ValidationError)), transaction.atomic():
                entry.save()
        letter.reply_to = self.create()
        with self.assertRaises(ValidationError):
            letter.save()

    def test_closed_by_an_issued_final_reply_to_the_same_incoming_only(self):
        received, other = self.received(), self.received()
        wrong = {
            "ليس رداً": self.issued(),
            "رد على غيره": self.issued(reply_to=other),
            "رد جزئي": self.issued(reply_to=received, closes_transaction=False),
            "لم يصدر": self.approved(reply_to=received),
        }
        for name, letter in wrong.items():
            with self.subTest(name), self.assertRaises(ValidationError):
                entry = self.fresh(received)
                entry.closed_by_reply = letter
                entry.save()

    def test_queryset_update_never_writes_the_relations(self):
        received, letter = self.received(), self.create()
        for row, values in ((letter, {"reply_to": received}), (received, {"closed_by_reply": letter})):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Entry.objects.filter(pk=row.pk).update(**values)

    def test_reply_is_frozen_with_the_number(self):
        received = self.received()
        letter = self.approved(reply_to=received)
        for values in ({"reply_to": None}, {"closes_transaction": False}):
            entry = self.fresh(letter)
            for field, value in values.items():
                setattr(entry, field, value)
            with self.subTest(values=values), self.assertRaises(ValidationError):
                entry.save()
        self.assertRefused(self.reply, letter, None)
        self.assertRefused(self.reply, letter, received, False)


class CloseByReplyTests(ReplyTestCase):
    def state(self, entry):
        entry = self.fresh(entry)
        return entry.status, entry.close_reason, entry.closed_by_reply

    def test_final_reply_closes_on_signed_copy(self):
        for make in (self.create, self.ready):
            received = self.received()
            letter = make(reply_to=received)
            self.call("submit", letter)
            self.approve(letter)
            self.sign(letter)
            with self.subTest(kind=letter.kind):
                self.assertEqual(self.fresh(letter).status, Status.ISSUED)
                self.assertEqual(self.state(received), (Status.CLOSED, REASON, letter))
                entry = self.fresh(received)
                self.assertEqual(entry.closed_by, self.preparer)
                self.assertIsNotNone(entry.closed_at)
                event = self.events("incoming_closed").last()
                self.assertEqual((event.object_id, event.actor), (str(received.pk), self.preparer))
                self.assertEqual(event.detail["related_entry_id"], str(letter.pk))

    def test_partial_reply_keeps_open(self):
        received = self.received()
        self.issued(reply_to=received, closes_transaction=False)
        self.assertEqual(self.state(received), (Status.REGISTERED, "", None))
        self.refer(received, self.preparer)
        self.issued(reply_to=received, closes_transaction=False)
        self.assertEqual(self.state(received), (Status.REFERRED, "", None))
        self.assertFalse(self.events("incoming_closed").exists())
        letter = self.issued(reply_to=received)  # ثم الرد النهائي على المحال
        self.assertEqual(self.state(received), (Status.CLOSED, REASON, letter))

    def test_approval_alone_does_not_close(self):
        received = self.received()
        self.approved(reply_to=received)
        self.assertEqual(self.state(received), (Status.REGISTERED, "", None))

    def test_cancelled_reply_leaves_the_incoming_open(self):
        received = self.received()
        self.call("cancel", self.approved(reply_to=received), "لم يخرج", actor=self.director)
        self.assertEqual(self.state(received), (Status.REGISTERED, "", None))

    def test_second_signed_copy_does_nothing(self):
        received = self.received()
        letter = self.issued(reply_to=received)
        entries.reopen(received.pk, "ورد ملحق", actor=self.director, ip=IP)
        self.sign(letter)
        self.assertEqual(self.state(received), (Status.REGISTERED, REASON, letter))
        self.assertEqual(self.events("incoming_closed").count(), 1)

    def test_manually_closed_stays_as_closed(self):
        received = self.received()
        letter = self.approved(reply_to=received)
        self.close(received, "انتهى قبل الرد")
        before = Entry.objects.filter(pk=received.pk).values().get()
        self.sign(letter)
        self.assertEqual(self.fresh(letter).status, Status.ISSUED)
        self.assertEqual(Entry.objects.filter(pk=received.pk).values().get(), before)
        self.assertEqual(self.events("incoming_closed").count(), 1)

    def test_two_final_replies(self):
        received = self.received()
        first, second = self.approved(reply_to=received), self.approved(reply_to=received)
        self.sign(second)
        self.sign(first)
        self.assertEqual(self.fresh(first).status, Status.ISSUED)
        self.assertEqual(self.state(received), (Status.CLOSED, REASON, second))

    def test_manual_close_after_reopen_clears_reply(self):
        received = self.received()
        self.refer(received, self.preparer)
        letter = self.issued(reply_to=received)
        entries.reopen(received.pk, "ورد ملحق", actor=self.director, ip=IP)
        self.assertEqual(self.state(received), (Status.REFERRED, REASON, letter))  # «آخر إغلاق» باقٍ حتى الإغلاق التالي
        self.close(received, "انتهى ثانية")
        self.assertEqual(self.state(received), (Status.CLOSED, "انتهى ثانية", None))

    def test_incoming_hidden_from_the_signer_is_closed_all_the_same(self):
        received = self.received(self.director)
        letter = self.create(self.director, reply_to=received, engagement=self.engagement)
        self.call("submit", letter, actor=self.director, reviewer=self.deputy)
        self.call("review", letter, actor=self.deputy)
        self.approve(letter)
        self.assertNotIn(received, outgoing.replyable(self.member_auditor))
        Entry.objects.filter(pk=letter.pk).get().participants.create(user=self.member_auditor)
        self.sign(letter, self.member_auditor)
        self.assertEqual(self.state(received), (Status.CLOSED, REASON, letter))

    def test_audit_failure_issues_and_closes_nothing(self):
        received = self.received()
        letter = self.approved(reply_to=received)
        real = outgoing.record.__globals__["auditlog"].record

        def fail(code, **kwargs):
            if code == "incoming_closed":
                raise RuntimeError("audit down")
            return real(code, **kwargs)

        with mock.patch("apps.correspondence.common.auditlog.record", side_effect=fail):
            self.assertRefused(self.sign, letter, error=RuntimeError)


class SetReplyTests(ReplyTestCase):
    def linked(self, entry):
        entry = self.fresh(entry)
        return entry.reply_to, entry.closes_transaction

    def test_creation_accepts_the_reply_and_records_it(self):
        received = self.received()
        for make in (self.create, self.ready):
            letter = make(reply_to=received, closes_transaction=False)
            with self.subTest(kind=letter.kind):
                self.assertEqual(self.linked(letter), (received, False))
                event = self.events("outgoing_reply_set").last()
                self.assertEqual(event.object_id, str(letter.pk))
                self.assertEqual((event.detail["related_entry_id"], event.detail["closes_transaction"]), (str(received.pk), False))
                created = self.events("outgoing_created").last()
                self.assertNotIn(str(received.pk), json.dumps(created.detail))
        self.assertEqual(self.linked(self.create()), (None, True))
        self.assertEqual(self.events("outgoing_reply_set").count(), 2)

    def test_set_change_and_remove(self):
        first, second, letter = self.received(), self.received(), self.create()
        for received, closes, target in ((first, True, first), (first, False, first), (second, True, second), (None, True, second)):
            self.reply(letter, received, closes)
            with self.subTest(received=received, closes=closes):
                self.assertEqual(self.linked(letter), (received, closes))
                event = self.events("outgoing_reply_set").last()
                self.assertEqual((event.detail["related_entry_id"], event.detail["closes_transaction"]), (str(target.pk), closes))
                self.assertEqual(event.detail.get("removed", False), received is None)
                for word in ("طلب بيانات", "جهة خارجية"):
                    self.assertNotIn(word, json.dumps(event.detail, ensure_ascii=False))
        self.assertEqual(self.events("outgoing_reply_set").count(), 4)

    def test_same_choice_records_nothing(self):
        received = self.received()
        letter = self.create(reply_to=received)
        before = AuditEvent.objects.count()
        self.reply(letter, received)
        self.assertEqual(AuditEvent.objects.count(), before)

    def test_removing_what_is_not_there_is_refused(self):
        self.assertRefused(self.reply, self.create(), None)

    def test_setting_reply_keeps_review(self):
        letter, received = self.reviewed(), self.received(self.director)
        before = Entry.objects.filter(pk=letter.pk).values().get()
        self.reply(letter, received, actor=self.director)
        after = Entry.objects.filter(pk=letter.pk).values().get()
        changed = {field for field, value in after.items() if value != before[field]}
        self.assertEqual(changed, {"reply_to_id", "updated_at"})
        self.assertEqual(self.fresh(letter).participants.count(), 1)
        self.approve(letter)
        self.assertEqual(self.fresh(letter).status, Status.APPROVED)

    def test_only_preparers_set_it_and_only_before_the_number(self):
        member, shared = self.member_auditor, {"engagement": self.engagement}
        letter, received = self.create(member, **shared), self.received(member, **shared)
        with self.assertRaises(Http404):
            self.reply(letter, received, actor=self.other_head, seen="x")
        for user in (self.viewer, self.sysadmin, self.auditee):
            with self.subTest(user=user.username), self.assertRaises(Http404):
                self.reply(letter, received, actor=user, seen="x")
        self.reply(letter, received, actor=self.member_auditor)
        self.assertEqual(self.linked(letter), (received, True))
        real = User.has_permission
        with mock.patch.object(User, "has_permission", lambda user, code: code != "correspondence.prepare" and real(user, code)):
            with self.assertRaises(PermissionDenied):
                self.reply(letter, received, False, actor=member)

    def test_hidden_incoming_cannot_be_replied(self):
        """المحجوب والمغلق وما لا وجود له وما ليس وارداً: رفض واحد بنصه وحقله."""
        letter = self.create()
        closed = self.received()
        self.close(closed)
        targets = {
            "hidden": self.received(self.director).pk, "closed": closed.pk, "missing": uuid.uuid4(), "malformed": "17",
            "outgoing": self.create().pk, "itself": letter.pk,
        }
        seen, texts = outgoing.reply_token(letter), set()
        for name, target in targets.items():
            with self.subTest(name):
                refusal = self.assertRefused(outgoing.set_reply, letter.pk, target, True, seen_reply=seen, actor=self.preparer, ip=IP)
                texts.add(json.dumps(refusal.message_dict, ensure_ascii=False))
                refusal = self.assertRefused(self.create, reply_to=target)
                texts.add(json.dumps(refusal.message_dict, ensure_ascii=False))
        self.assertEqual(len(texts), 1)

    def test_replyable_is_what_is_visible_and_open(self):
        received, closed, archived = self.received(), self.received(), self.received()
        self.received(self.director)
        self.close(closed)
        self.close(archived)
        self.create()
        self.assertEqual(list(outgoing.replyable(self.preparer)), [received])
        entries.reopen(closed.pk, "سبب", actor=self.director, ip=IP)
        self.assertCountEqual(outgoing.replyable(self.preparer), [received, closed])
        with mock.patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(days=400)):
            self.assertRefused(self.create, reply_to=archived)  # مؤرشف
            self.assertIn(received, outgoing.replyable(self.preparer))  # مفتوح من سنة سابقة
        self.assertFalse(outgoing.replyable(self.auditee).exists())

    def test_flag_changes_after_the_incoming_was_closed(self):
        received = self.received()
        letter = self.create(reply_to=received)
        self.close(received)
        self.reply(letter, received, False)
        self.assertEqual(self.linked(letter), (received, False))

    def test_reply_changed_since_page_opened_refused(self):
        received, other = self.received(), self.received()
        changes = {
            "set": (None, True, received, True), "changed": (received, True, other, True),
            "flag": (received, True, received, False), "removed": (received, True, None, True),
        }
        for name, (old, closes, new, new_closes) in changes.items():
            for step in ("submit", "review", "approve", "set_reply"):
                letter = self.create(self.director, reply_to=old, closes_transaction=closes)
                if step in ("review", "approve"):
                    self.call("submit", letter, actor=self.director, reviewer=self.deputy)
                if step == "approve":
                    self.call("review", letter, actor=self.deputy)
                seen = outgoing.reply_token(self.fresh(letter))
                self.reply(letter, new, new_closes, actor=self.director)
                with self.subTest(change=name, step=step):
                    if step == "set_reply":
                        refusal = self.assertRefused(self.reply, letter, other, False, actor=self.director, seen=seen)
                    else:
                        kwargs = {"reviewer": self.deputy} if step == "submit" else {}
                        actor = self.deputy if step == "review" else self.director
                        refusal = self.assertRefused(self.call, step, letter, actor=actor, seen_reply=seen, **kwargs)
                    self.assertEqual(refusal.code, outgoing.STALE)
        letter = self.create()
        self.assertEqual(self.assertRefused(self.call, "submit", letter, seen_reply="").code, outgoing.STALE)

    def test_token_tells_nothing_about_the_incoming(self):
        received = self.received()
        first, second = self.create(reply_to=received), self.create(reply_to=received)
        tokens = {outgoing.reply_token(first), outgoing.reply_token(second), outgoing.reply_token(self.create())}
        self.assertEqual(len(tokens), 3)  # يختلف بين كتابين يردان على الوارد نفسه
        for token in tokens:
            self.assertRegex(token, r"^[0-9a-f]{64}$")

    def test_incoming_changed_while_waiting_for_the_lock(self):
        """ما قُرئ بلا قفل تغيّر حتى أُقفل: يُرفض بـ«أعد المحاولة» ولا يُنفَّذ على وارد لم يُقفل."""
        received, other = self.received(), self.received()
        for step in ("submit", "approve", "attach_signed", "reclassify", "set_reply"):
            letter = self.create(reply_to=received)
            if step in ("approve", "attach_signed"):
                self.call("submit", letter)
            if step == "attach_signed":
                self.approve(letter)
            module = entries if step == "reclassify" else outgoing
            real = module.locked_entry

            def swap(user, entry_id, **filters):
                entry = real(user, entry_id, **filters)
                entry.reply_to = other
                return entry

            action = {
                "submit": lambda: self.call("submit", letter), "approve": lambda: self.approve(letter),
                "attach_signed": lambda: self.sign(letter), "reclassify": lambda: self.raise_level(letter),
                "set_reply": lambda: self.reply(letter, received, False),
            }[step]
            with self.subTest(step), mock.patch.object(module, "locked_entry", side_effect=swap):
                self.assertIn("أعد المحاولة", self.assertRefused(action).messages[0])


class ClassificationTests(ReplyTestCase):
    def levels(self, *rows):
        return [self.fresh(row).classification for row in rows]

    def test_reply_inherits_top_secret(self):
        received, letter = self.received(classification=Classification.TOP_SECRET), self.create()
        made = self.create(reply_to=received)
        self.reply(letter, received)
        self.assertEqual(self.levels(made, letter), ["top_secret"] * 2)
        self.assertEqual(self.fresh(letter).circulation_scope, letter.circulation_scope)
        event = self.events("entry_reclassified").get()
        self.assertEqual((event.object_id, event.detail["related_entry_id"]), (str(letter.pk), str(received.pk)))
        for row in (made, letter):
            refusal = self.assertRefused(self.raise_level, row, Classification.SECRET)
            self.assertIn("سري للغاية", refusal.messages[0])
        form = self.page(self.director, letter).context["reclassify_form"]
        self.assertEqual([value for value, _label in form.fields["classification"].choices], ["top_secret"])
        self.raise_level(received, Classification.SECRET)  # خفض الوارد لا يخفض ردوده، ثم تُخفض
        self.assertEqual(self.levels(made, letter), ["top_secret"] * 2)
        self.raise_level(letter, Classification.SECRET)
        self.assertEqual(self.levels(letter), ["secret"])

    def test_only_who_may_reclassify_raises_a_letter_by_its_reply(self):
        member = self.member_auditor
        letter = self.create(self.director, engagement=self.engagement)
        top, plain = (self.received(self.director, classification=level) for level in (Classification.TOP_SECRET, Classification.SECRET))
        hidden = self.received(self.director, classification=Classification.TOP_SECRET)
        self.refer(top, member), self.refer(plain, member)
        refusal = self.assertRefused(self.reply, letter, top, actor=member)
        unseen = self.assertRefused(self.reply, letter, hidden, actor=member)
        self.assertNotEqual(refusal.messages, unseen.messages)
        missing = self.assertRefused(
            outgoing.set_reply, letter.pk, uuid.uuid4(), True, seen_reply=outgoing.reply_token(letter), actor=member, ip=IP
        )
        self.assertEqual(unseen.message_dict, missing.message_dict)
        self.reply(letter, plain, actor=member)  # لا يتغير التصنيف
        self.assertEqual(self.levels(letter), ["secret"])
        self.reply(letter, top, actor=self.deputy)
        own = self.create(member)
        self.reply(own, top, actor=member)
        self.assertEqual(self.levels(letter, own), ["top_secret"] * 2)

    def test_raising_the_incoming_raises_its_replies(self):
        received = self.received()
        draft, pending = self.create(reply_to=received), self.pending(reply_to=received)
        approved, cancelled = self.approved(reply_to=received), self.approved(reply_to=received)
        self.call("cancel", cancelled, "لم يخرج", actor=self.director)
        reviewed = self.reviewed()
        self.reply(reviewed, received, actor=self.director)
        deleted, unrelated = self.create(reply_to=received), self.create()
        self.call("delete_draft", deleted)
        replies = [draft, pending, approved, cancelled, reviewed]
        before = [(outgoing.content_fingerprint(self.fresh(row)), self.fresh(row).status, self.fresh(row).review_fingerprint) for row in replies]
        self.raise_level(received, Classification.RESTRICTED)  # ما دون «سري للغاية» لا يتبعه
        self.raise_level(received, Classification.SECRET)
        self.assertEqual(self.levels(*replies), ["secret"] * 5)
        self.raise_level(received)
        self.assertEqual(self.levels(*replies), ["top_secret"] * 5)
        self.assertEqual(self.levels(deleted, unrelated), ["secret"] * 2)
        after = [(outgoing.content_fingerprint(self.fresh(row)), self.fresh(row).status, self.fresh(row).review_fingerprint) for row in replies]
        self.assertEqual(after, before)
        followed = self.events("entry_reclassified").filter(detail__related_entry_id=str(received.pk))
        self.assertCountEqual(followed.values_list("object_id", flat=True), [str(row.pk) for row in replies])
        self.approve(reviewed)

    def test_a_start_letter_that_replies_raises_its_cancellation_too(self):
        received = self.received(self.director)
        start = self.draft()
        self.reply(start, received, actor=self.director)
        self.approve(self.submitted(start, self.director))
        self.mark_cancelled()
        self.handle()
        cancellation = self.cancellation_letter()
        self.raise_level(received)
        self.assertEqual(self.levels(start, cancellation), ["top_secret"] * 2)

    def test_issued_reply_raised_after_it_closed_the_incoming(self):
        received = self.received()
        letter = self.issued(reply_to=received)
        self.raise_level(received)
        self.assertEqual(self.levels(received, letter), ["top_secret"] * 2)
        self.assertEqual(self.fresh(received).closed_by_reply, letter)


class PageTests(ReplyTestCase):
    """ما تعرضه الصفحات، ولمن. `member_auditor` يرى قيود المهمة، ولا يرى الوارد الذي سجّله المدير بلا مهمة."""

    def html(self, user, entry, prefix="", **extra):
        response = self.as_user(user).get(prefix + reverse("correspondence:entry_detail", args=[entry.pk]), **extra)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def link(self, entry, prefix=""):
        return f'href="{prefix}{reverse("correspondence:entry_detail", args=[entry.pk])}"'

    def hidden_reply(self, **fields):
        """كتاب مهمة يراه فريقها، ووارده عند المدير وحده."""
        received = self.received(self.director, subject="وارد محجوب", party_name="جهة محجوبة")
        return received, self.create(self.director, reply_to=received, engagement=self.engagement, **fields)

    def assertAbsent(self, html, received):
        for trace in (str(received.pk), received.reference, "وارد محجوب", "جهة محجوبة"):
            self.assertNotIn(trace, html)

    def test_hidden_incoming_absent_from_html_and_htmx(self):
        """صفحة كتاب له وارد محجوب كصفحة كتاب بلا وارد: لا رابط ولا علامة ولا حدث في السجل الزمني."""
        received, letter = self.hidden_reply()
        plain = self.create(self.director, engagement=self.engagement)

        def neutral(html, entry):
            html = html.replace(str(entry.pk), "ID")
            html = re.sub(r"\b[A-Za-z0-9]{64}\b", "", html)  # رمزا الصفحة المرئية ورمز CSRF
            return re.sub(r"\d{4}/\d\d/\d\d \d\d:\d\d", "", html)

        for submitted in (False, True):
            if submitted:
                for row in (letter, plain):
                    self.call("submit", row, actor=self.director, reviewer=self.division_head)
            for user in (self.member_auditor, self.division_head):
                for prefix in PREFIXES:
                    for extra in ({}, {"HTTP_HX_REQUEST": "true"}, {"HTTP_X_UAS_EDITOR": "1"}):
                        with self.subTest(user=user.username, prefix=prefix, submitted=submitted, **extra):
                            html = self.html(user, letter, prefix, **extra)
                            self.assertAbsent(html, received)
                            self.assertEqual(neutral(html, letter), neutral(self.html(user, plain, prefix, **extra), plain))
            self.assertIn(self.link(received), self.html(self.director, letter))
        for name, args in (("letter_create", ()), ("ready_create", ()), ("letter_edit", (letter.pk,)), ("entry_list", ())):
            for extra in ({}, {"HTTP_X_UAS_EDITOR": "1"}, {"HTTP_HX_REQUEST": "true"}):
                with self.subTest(page=name, **extra):
                    self.assertAbsent(self.get(self.member_auditor, name, *args, **extra).content.decode(), received)

    def test_refusals_of_hidden_and_missing_look_alike(self):
        received, letter = self.hidden_reply()
        bodies = set()
        for target in (received.pk, uuid.uuid4()):
            self.assertEqual(self.get(self.member_auditor, "letter_create", query={"reply_to": str(target)}).status_code, 404)
            response = self.post(
                self.member_auditor, "entry_reply", letter.pk,
                data={"reply_to": str(target), "closes_transaction": "on", "seen_reply": outgoing.reply_token(self.fresh(letter))},
                follow=True,
            )
            bodies.add(self.messages(response))
            self.assertAbsent(response.content.decode(), received)
            page = self.post(self.member_auditor, "letter_create", data=self.text_data(reply_to=str(target)))
            bodies.add(json.dumps(page.context["form"].errors.get("reply_to")))
        self.assertEqual(len(bodies), 2)
        self.assertEqual(self.fresh(letter).reply_to, received)

    def test_clearing_a_hidden_reply_is_refused_like_clearing_none(self):
        received, letter = self.hidden_reply()
        plain = self.create(self.director, engagement=self.engagement)
        texts = {str(self.assertRefused(self.reply, row, None, actor=self.member_auditor).message_dict) for row in (letter, plain)}
        self.assertEqual(len(texts), 1)
        self.assertEqual(self.fresh(letter).reply_to, received)

    def test_chain_hides_invisible_entries(self):
        received = self.received(self.director, engagement=self.engagement, subject="وارد المهمة")
        shown = self.create(self.director, reply_to=received, engagement=self.engagement, closes_transaction=False)
        hidden = self.create(self.director, reply_to=received)
        for prefix in PREFIXES:
            with self.subTest(prefix=prefix):
                page = self.html(self.member_auditor, received, prefix)
                self.assertIn(LINKED[prefix], page)
                self.assertIn(self.link(shown, prefix), page)
                self.assertNotIn(str(hidden.pk), page)
                self.assertIn(self.link(received, prefix), self.html(self.member_auditor, shown, prefix))
                everything = self.html(self.director, shown, prefix)
                self.assertIn(self.link(received, prefix), everything)
                self.assertIn(self.link(hidden, prefix), everything)
        self.raise_level(received)  # محجوب الآن عن الفريق ومعه رداه
        for entry in (received, shown, hidden):
            self.assertEqual(self.get(self.member_auditor, "entry_detail", entry.pk).status_code, 404)
        alone = self.create(self.director)
        self.assertNotIn(LINKED[""], self.html(self.director, alone))

    def test_siblings_are_not_reached_through_a_hidden_incoming(self):
        received, first = self.hidden_reply()
        second = self.create(self.director, reply_to=received, engagement=self.engagement)
        page = self.html(self.member_auditor, first)
        self.assertNotIn(str(second.pk), page)
        self.assertNotIn(LINKED[""], page)

    def test_chain_reaches_the_start_letter_and_its_cancellation(self):
        received = self.received(self.director)
        start = self.draft()
        self.reply(start, received, actor=self.director)
        self.approve(self.submitted(start, self.director))
        self.mark_cancelled()
        self.handle()
        rows = [received, start, self.cancellation_letter()]
        for entry in rows:
            page = self.html(self.director, entry)
            for other in rows:
                if other != entry:
                    with self.subTest(entry=entry.kind, other=other.kind):
                        self.assertIn(self.link(other), page)

    def test_close_reason_hides_top_secret_reply(self):
        received = self.received(self.director, engagement=self.engagement)
        letter = self.create(self.director, reply_to=received, engagement=self.engagement)
        self.call("submit", letter, actor=self.director, reviewer=self.deputy)
        self.call("review", letter, actor=self.deputy)
        self.approve(letter)
        self.sign(letter, self.director)
        letter = self.fresh(letter)
        for user in (self.member_auditor, self.director):
            page = self.html(user, received)
            self.assertIn(REASON, page)
            self.assertIn(letter.reference, page)
        self.raise_level(letter)  # رُفع بعد الإغلاق
        page = self.html(self.member_auditor, received)
        self.assertIn(REASON, page)
        for trace in (letter.reference, str(letter.pk)):
            self.assertNotIn(trace, page)
        self.assertIn(letter.reference, self.html(self.director, received))

    def test_reply_button_opens_the_letter_filled(self):
        received = self.received(self.member_auditor, engagement=self.engagement, party_name="شركة الأمثلة")
        self.refer(received, self.preparer)
        url = f'{reverse("correspondence:letter_create")}?reply_to={received.pk}'
        for prefix in PREFIXES:
            with self.subTest(prefix=prefix):
                self.assertIn(f'href="{prefix}{url}"', self.html(self.preparer, received, prefix))
                form = self.as_user(self.preparer).get(prefix + url).context["form"]
                self.assertEqual((form["reply_to"].value(), form["addressee"].value()), (received.pk, "شركة الأمثلة"))
                self.assertIsNone(form["engagement"].value())  # ليست من نطاقه
        form = self.as_user(self.member_auditor).get(url).context["form"]
        self.assertEqual(form["engagement"].value(), self.engagement.pk)
        response = self.post(self.preparer, "letter_create", data=self.text_data(reply_to=str(received.pk), closes_transaction="on"))
        letter = Entry.objects.get(reply_to=received)
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[letter.pk]), fetch_redirect_response=False)
        self.assertTrue(letter.closes_transaction)
        self.close(received)
        self.assertNotIn(url, self.html(self.preparer, received))
        self.assertEqual(self.as_user(self.preparer).get(url).status_code, 404)
        self.assertEqual(self.get(self.preparer, "letter_create", query={"reply_to": "17"}).status_code, 404)

    def test_reply_to_a_top_secret_incoming_starts_as_one(self):
        received = self.received(classification=Classification.TOP_SECRET)
        form = self.get(self.preparer, "letter_create", query={"reply_to": str(received.pk)}).context["form"]
        self.assertEqual(form["classification"].value(), Classification.TOP_SECRET)

    def test_unchecked_flag_makes_a_partial_reply(self):
        received = self.received()
        self.post(self.preparer, "letter_create", data=self.text_data(reply_to=str(received.pk)))
        self.assertFalse(Entry.objects.get(reply_to=received).closes_transaction)

    def test_flag_is_shown_to_who_decides(self):
        received = self.received()
        letter = self.pending(reply_to=received)
        final = {"": "هذا رد نهائي على الوارد", "/en": "This is a final reply"}
        for prefix, words in final.items():
            self.assertIn(words, self.html(self.director, letter, prefix))
        self.reply(letter, received, False)
        for prefix, words in final.items():
            self.assertNotIn(words, self.html(self.director, letter, prefix))
        self.assertIn("هذا رد جزئي على الوارد", self.html(self.director, letter))

    def test_forms_carry_the_reply_seen(self):
        received = self.received()
        letter = self.create(reply_to=received)
        page = self.html(self.preparer, letter)
        seen = set(re.findall(r'name="seen_reply" value="(\w+)"', page))
        self.assertEqual(seen, {outgoing.reply_token(letter)})
        content = {"seen_fingerprint": self.seen(letter)}
        response = self.post(self.preparer, "submit", letter.pk, data=content, follow=True)
        self.assertIn("تغيّر الكتاب بعد فتح الصفحة", self.messages(response))
        self.post(self.preparer, "submit", letter.pk, data={**content, "seen_reply": seen.pop()})
        self.assertEqual(self.fresh(letter).status, Status.PENDING)
        page = self.html(self.director, letter)
        token = re.search(r'name="seen_reply" value="(\w+)"', page)[1]
        self.reply(letter, received, False)
        self.post(self.director, "approve", letter.pk, data={**content, "seen_reply": token})
        self.assertEqual(self.fresh(letter).status, Status.PENDING)

    def test_changing_the_reply_from_the_page(self):
        received, other, letter = self.received(), self.received(), self.create()
        for prefix, choice, closes, message in (
            ("", received, True, "حُفظ الوارد"), ("/en", other, False, "saved"), ("", None, True, "حُفظ الوارد"),
        ):
            form = self.page(self.preparer, letter).context["reply_form"]
            data = {"reply_to": str(choice.pk) if choice else "", "seen_reply": form["seen_reply"].value()}
            if closes:
                data["closes_transaction"] = "on"
            url = prefix + reverse("correspondence:entry_reply", args=[letter.pk])
            response = self.as_user(self.preparer).post(url, data, follow=True)
            with self.subTest(choice=choice):
                self.assertIn(message, self.messages(response))
                self.assertEqual((self.fresh(letter).reply_to, self.fresh(letter).closes_transaction), (choice, closes))
        self.assertIsNone(self.page(self.preparer, self.approved()).context["reply_form"])

    def test_colleague_does_not_raise_a_letter_through_the_page(self):
        """عضو الفريق يرى كتاب المدير ووارداً «سري للغاية» محالاً إليه، ولا يرفع الكتاب بربطه به."""
        letter = self.create(self.director, engagement=self.engagement)
        received = self.received(self.director, classification=Classification.TOP_SECRET)
        self.refer(received, self.member_auditor)
        data = {"reply_to": str(received.pk), "closes_transaction": "on", "seen_reply": outgoing.reply_token(letter)}
        for prefix, text in (("", "اطلب من مُعدّه أو من مدير القسم"), ("/en", "Ask the person who prepared it or the Head of Department")):
            with self.subTest(prefix=prefix):
                url = prefix + reverse("correspondence:entry_reply", args=[letter.pk])
                response = self.as_user(self.member_auditor).post(url, data, follow=True)
                self.assertRedirects(response, prefix + reverse("correspondence:entry_detail", args=[letter.pk]))
                self.assertContains(response, text)
        after = self.fresh(letter)
        self.assertEqual((after.reply_to, after.classification), (None, "secret"))
        # ولا يُعرض له ما سيُرفض، ويُعرض للمدير وفي كتابه هو
        offered = lambda user, entry: received in self.page(user, entry).context["reply_form"].fields["reply_to"].queryset
        self.assertFalse(offered(self.member_auditor, letter))
        self.assertTrue(offered(self.director, letter))
        self.assertTrue(offered(self.member_auditor, self.create(self.member_auditor, engagement=self.engagement)))

    def test_query_counts_do_not_grow_with_replies(self):
        member, shared = self.member_auditor, {"engagement": self.engagement}
        received = self.received(member, **shared)
        letter = self.create(member, reply_to=received, **shared)
        self.create(member, reply_to=received, **shared)  # كتاب ثانٍ، فتبلغ السلسلة عمقها

        def counts():
            found = []
            for user in (member, self.director):
                self.as_user(user)
                for name, args in (("entry_detail", (received.pk,)), ("entry_detail", (letter.pk,)), ("entry_list", ()), ("letter_create", ())):
                    with CaptureQueriesContext(connection) as captured:
                        self.assertEqual(self.get(user, name, *args).status_code, 200)
                    found.append(len(captured))
            return found

        before = counts()
        for _ in range(8):
            self.create(member, reply_to=received, **shared)
            self.received(member)
        self.assertEqual(counts(), before)


class RelatedEventTests(ReplyMixin, ReferralMixin, AuditLogIsolationTestCase):
    """حدث يذكر قيداً آخر تُحجب تفاصيله عمن لا يرى القيدين معاً الآن، في الصفحة والنافذة والتصدير."""

    fresh = EngagementLetterTestCase.fresh
    received = ReplyMixin.received

    def setUp(self):
        with mock.patch("tests.test_correspondence_replies.set_opening_number"):  # افتتحه IncomingTestCase
            super().setUp()
        set_opening_number(Direction.OUTGOING, 39, actor=self.director, ip=IP)
        self.shared = {"engagement": self.engagement}

    def letter(self, **fields):
        return self.outgoing(kind=Kind.GENERAL, body="نص", addressee="جهة", created_by=self.director, **fields)

    def assertDetail(self, user, event, hidden):
        for lang, message in HIDDEN.items():
            for dialog in (False, True):
                with self.subTest(user=user.username, lang=lang, dialog=dialog):
                    page = self.detail(user, event, lang, dialog)
                    self.assertEqual(message in page, hidden)
                    self.assertEqual(event.detail["related_entry_id"] in page, not hidden)
            with self.subTest(user=user.username, lang=lang, surface="export"):
                texts = [row[DETAIL] for row in self.exported(user, lang) if row[OBJECT_ID] == event.object_id]
                self.assertEqual(any(event.detail["related_entry_id"] in text for text in texts), not hidden)
                self.assertTrue(texts)

    def test_both_entries_must_be_visible(self):
        """مسؤول الشعبة يرى قيود المهمة وحدها."""
        for name, received_in, letter_in, hidden in (
            ("يراهما", self.shared, self.shared, False), ("يرى الرد وحده", {}, self.shared, True), ("يرى الوارد وحده", self.shared, {}, True),
        ):
            received, letter = self.received(self.director, **received_in), self.letter(**letter_in)
            self.reply(letter, received, actor=self.director)
            event = self.events("outgoing_reply_set").last()
            with self.subTest(name):
                self.assertDetail(self.division_head, event, hidden)
                self.assertDetail(self.director, event, False)

    def test_a_replaced_link_leaves_a_mark_without_its_id(self):
        """مسؤول الشعبة يستبدل وارداً لا يراه: في الحدث أن ارتباطاً سابقاً زال، بلا معرّفه."""
        hidden, letter = self.received(self.director), self.letter(**self.shared)
        first, second = (self.received(self.director, **self.shared) for _ in range(2))
        steps = (
            ("أول ربط", hidden, True, self.director, False), ("استبدال محجوب", first, True, self.division_head, True),
            ("العلامة وحدها", first, False, self.division_head, False), ("استبدال ظاهر", second, True, self.division_head, True),
            ("فك", None, True, self.division_head, False),
        )
        for name, received, closes, actor, replaced in steps:
            before = self.fresh(letter).reply_to_id
            self.reply(letter, received, closes, actor=actor)
            event = self.events("outgoing_reply_set").last()
            with self.subTest(name):
                self.assertEqual(event.detail.get("previous_replaced", False), replaced)
                if replaced:
                    self.assertNotIn(str(before), json.dumps(event.detail))
                for lang, label in (("ar", "حلّ محل وارد سابق"), ("en", "Replaced an earlier incoming letter")):
                    self.assertEqual(label in self.detail(self.director, event, lang), replaced)
        self.reply(letter, hidden, actor=self.director)
        self.reply(letter, self.received(self.director), actor=self.director)
        event = self.events("outgoing_reply_set").last()
        self.assertDetail(self.division_head, event, True)
        self.assertNotIn("حلّ محل وارد سابق", self.detail(self.division_head, event, "ar"))

    def test_raising_either_entry_hides_the_event_from_now_on(self):
        received, letter = self.received(self.director, **self.shared), self.letter(**self.shared)
        self.reply(letter, received, actor=self.director)
        event = self.events("outgoing_reply_set").last()
        self.assertDetail(self.division_head, event, False)
        self.raise_level(letter)
        self.assertDetail(self.division_head, event, True)

    def test_the_key_counts_on_any_object(self):
        """كما سيسجّله إنشاء مهمة من وارد: من يرى المهمة دون واردها لا يقرأ التفاصيل."""
        from apps.auditlog.service import record

        seen, hidden = self.received(self.director, **self.shared), self.received(self.director)
        for target, is_hidden in ((seen.pk, False), (hidden.pk, True), (uuid.uuid4(), True), ("ليس-معرّفاً", True)):
            event = record(
                "engagement_created", actor=self.director, object_type="Engagement", object_id=self.engagement.pk, related_entry_id=str(target)
            )
            with self.subTest(target=target):
                self.assertDetail(self.division_head, event, is_hidden)


@skipUnlessDBFeature("has_select_for_update")
class LockOrderTests(ReplyTestCase):
    def locks(self, action):
        with CaptureQueriesContext(connection) as captured:
            action()
        assert_rows_locked_before_first_event(self, captured)
        found = []
        for query in captured.captured_queries:
            if " FOR UPDATE" in query["sql"] and 'FROM "auditlog_' not in query["sql"]:
                found.append(query["sql"].replace("-", ""))
        return found

    def assertOrder(self, action, *rows):
        """`rows` بترتيب قفلها: صف قيد بمعرّفه، أو اسم جدول، أو None لما يُقفل بشرط."""
        found = self.locks(action)
        self.assertEqual(len(found), len(rows), found)
        for sql, row in zip(found, rows):
            if row is not None:
                self.assertIn(row if isinstance(row, str) else row.pk.hex, sql)

    def test_the_incoming_comes_after_the_engagement_and_before_the_letter(self):
        received = self.received(self.member_auditor, engagement=self.engagement)
        engagement, counter = "engagements_engagement", "correspondence_registercounter"
        made = []
        self.assertOrder(lambda: made.append(self.create(self.member_auditor, reply_to=received, engagement=self.engagement)), engagement, received)
        letter = made[0]
        actor = self.member_auditor
        self.assertOrder(lambda: self.reply(letter, received, False, actor=actor), received, letter)
        self.reply(letter, received, actor=actor)
        self.assertOrder(lambda: self.call("submit", letter, actor=actor), engagement, received, letter)
        self.assertOrder(lambda: self.approve(letter), engagement, received, letter, counter)
        self.assertOrder(lambda: self.raise_level(letter), received, letter)
        self.assertOrder(lambda: self.sign(letter, actor), received, letter)
        self.assertEqual(self.fresh(received).status, Status.CLOSED)
        self.assertOrder(lambda: self.raise_level(received), received, None, None)
        self.assertEqual(self.fresh(letter).closed_by_reply, None)
        self.assertEqual(today(), self.fresh(letter).dated_on)

    def test_top_secret_link_saves_before_its_events(self):
        received, letter = self.received(classification=Classification.TOP_SECRET), self.create()
        self.assertOrder(lambda: self.reply(letter, received), received, letter)

    def test_a_cancellation_that_replies(self):
        start, entry = self.cancelled_with_letter()
        received = self.received(self.director)
        self.reply(entry, received, actor=self.director)
        self.assertOrder(lambda: self.raise_level(entry), received, start, entry)


class DivisionTests(ReplyTestCase):
    def test_assignee_replies_to_what_was_referred_to_him(self):
        """المحال إليه يرد، وتسقط رؤيته للوارد إذا نُقل ويبقى كتابه."""
        received = self.received(self.director)
        self.assertRefused(self.create, reply_to=received)
        self.refer(received, self.preparer)
        letter = self.create(reply_to=received)
        self.move(self.preparer, Division.CONTROL)
        self.assertNotIn(received, outgoing.replyable(User.objects.get(pk=self.preparer.pk)))
        self.call("submit", letter)
        self.assertNotIn(received.reference, self.page(User.objects.get(pk=self.preparer.pk), letter).content.decode())
