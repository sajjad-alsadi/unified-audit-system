"""إنشاء مهمة غير مجدولة من واردها المكلِّف، ومرجع تكليفها حين يصير الوارد «سري للغاية»
(docs/specs/correspondence.md §8.3 و§10 و§14، والمعياران 14 و21)."""
import json
import re
import uuid
from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import Division
from apps.auditlog.models import AuditEvent
from apps.correspondence import entries, outgoing, services, templating
from apps.correspondence.commissions import NEUTRAL_REFERENCE, commission_choices, commission_text, link_commission
from apps.correspondence.models import Classification, Direction, Entry, Kind, Purpose, Status, TemplateKey
from apps.engagements.models import Engagement, EngagementMember, EngagementStatus
from apps.universe.models import AuditableEntity
from tests.base import assert_rows_locked_before_first_event
from tests.test_correspondence_auditlog import DETAIL, HIDDEN, OBJECT_ID, AuditLogIsolationTestCase
from tests.test_correspondence_files import TEST_CARD
from tests.test_correspondence_incoming import IP
from tests.test_correspondence_outgoing import seen_now
from tests.test_correspondence_replies import ReplyTestCase

THEIRS, ON = "9/1/245", date(2026, 12, 3)
TEXT = "9/1/245 في 2026/12/03"
FIELD = "{مرجع_التكليف}"
PARTS = ("addressee", "subject", "body")
PREFIXES = ("", "/en")
UNKNOWN = "الوارد غير موجود أو مربوط بمهمة أو خارج نطاقك."


def form_data(entity, **fields):
    data = {
        "kind": "unscheduled", "engagement_year": "2026", "quarter": "q4", "division": Division.IT_PAYMENT_SYSTEMS,
        "linked_entity": str(entity.pk), "title_ar": "مهمة بتكليف", "engagement_type": "operational",
        "audit_method": "field_visit", "objective": "هدف", "scope": "نطاق", "commission_ref": "", "commission": "", **fields,
    }
    return {name: value for name, value in data.items() if value is not None}


class CommissionTestCase(ReplyTestCase):
    def commission(self, **fields):
        return self.received(**{"their_number": THEIRS, "their_date": ON, **fields})

    def post_form(self, user=None, prefix="", follow=False, **fields):
        url = prefix + reverse("engagements:engagement_create")
        return self.as_user(user or self.director).post(url, form_data(self.entity, **fields), follow=follow)

    def created(self, received=None, user=None, **fields):
        """المهمة كما ينشئها النموذج من وارد."""
        known = set(Engagement.objects.values_list("pk", flat=True))
        chosen = {"commission": str(received.pk)} if received else {}
        response = self.post_form(user, **{**chosen, **fields})
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        return Engagement.objects.exclude(pk__in=known).get()

    def commissioned(self, **fields):
        """(الوارد المكلِّف، مهمته وقد بدأت)."""
        received = self.commission(**fields)
        return received, self.started(self.created(received))

    def reference(self, engagement):
        return Engagement.objects.get(pk=engagement.pk).commission_ref

    def shown(self, entry):
        entry = self.fresh(entry)
        return entry.printed_addressee, entry.printed_subject, entry.printed_body

    def raised_message(self, entry, user=None):
        """رسالة الصفحة بعد رفع التصنيف."""
        data = {"classification": "top_secret", "circulation_scope": "limited_distribution"}
        response = self.post(user or self.director, "entry_reclassify", entry.pk, data=data, follow=True)
        return " ".join(str(message) for message in response.context["messages"])

    def link(self, entry, engagement, actor=None):
        return self.call("link_engagement", entry, engagement and engagement.pk, actor=actor or self.director)

    def assertNoLeak(self, text):
        self.assertNotIn(THEIRS, text)
        self.assertNotIn("2026/12/03", text)


class CreationTests(CommissionTestCase):
    def test_text_for_each_case(self):
        number = self.commission().number
        for fields, expected in (
            ({}, TEXT),
            ({"their_date": None}, THEIRS),
            ({"their_number": ""}, f"وارد {number + 3}/2026"),
            ({"their_number": "", "their_date": None}, f"وارد {number + 4}/2026"),
            ({"classification": "top_secret"}, NEUTRAL_REFERENCE),
            ({"classification": "top_secret", "their_number": ""}, NEUTRAL_REFERENCE),
        ):
            with self.subTest(fields=fields):
                received = self.commission(**fields)
                self.assertEqual(commission_text(received), expected)
                engagement = self.created(received)
                self.assertEqual((engagement.commission_ref, engagement.is_unscheduled), (expected, True))
                entry = self.fresh(received)
                self.assertEqual((entry.engagement, entry.is_commission), (engagement, True))
        self.assertEqual(NEUTRAL_REFERENCE, "تكليف محفوظ في سجل البريد")

    def test_linked_entry_leaves_choices(self):
        received, plain = self.commission(), self.commission()
        self.assertCountEqual(commission_choices(self.director), [received, plain])
        page = self.as_user(self.director).get(reverse("engagements:engagement_create"), {"kind": "unscheduled"})
        self.assertContains(page, f'value="{received.pk}"')
        self.created(received)
        self.assertCountEqual(commission_choices(self.director), [plain])
        page = self.as_user(self.director).get(reverse("engagements:engagement_create"), {"kind": "unscheduled"})
        self.assertNotContains(page, f'value="{received.pk}"')
        self.link(plain, self.engagement)
        self.assertFalse(commission_choices(self.director).exists())

    def test_choices_are_visible_unarchived_incoming_only(self):
        mine, secret = self.commission(), self.commission(actor=self.director, classification="top_secret")
        self.create()  # صادر
        old = {"year": 2025, "dated_on": date(2025, 12, 1)}
        archived = self.incoming(status=Status.CLOSED, **old)
        still_open = self.incoming(**old)
        self.close(self.commission())
        closed = Entry.objects.get(status=Status.CLOSED, year=2026)
        self.assertCountEqual(commission_choices(self.director), [mine, secret, still_open, closed])
        self.assertCountEqual(commission_choices(self.preparer), [mine, closed])  # ما سجّله وحده
        self.assertNotIn(archived, commission_choices(self.director))
        self.assertFalse(commission_choices(self.viewer).exists())

    def test_manual_text_still_works(self):
        engagement = self.created(commission_ref="تكليف شفهي 7")
        self.assertEqual(engagement.commission_ref, "تكليف شفهي 7")
        self.assertFalse(Entry.objects.filter(engagement=engagement).exists())
        self.assertFalse(self.events("entry_commission_linked").exists())
        event = self.events("engagement_created").last()
        self.assertEqual(event.detail["commission_ref"], "تكليف شفهي 7")
        self.assertNotIn("related_entry_id", event.detail)
        both = self.commission()
        engagement = self.created(both, commission_ref="تكليف بصياغتي")
        self.assertEqual((engagement.commission_ref, self.fresh(both).engagement), ("تكليف بصياغتي", engagement))

    def test_neither_choice_nor_text_refused(self):
        for prefix in PREFIXES:
            for text in ("", "   "):
                before = Engagement.objects.count(), AuditEvent.objects.count()
                response = self.post_form(prefix=prefix, commission_ref=text)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(list(response.context["form"].errors), ["commission_ref"])
                self.assertEqual((Engagement.objects.count(), AuditEvent.objects.count()), before)

    def test_one_refusal_for_hidden_linked_and_unknown(self):
        linked = self.commission()
        self.created(linked)
        archived = self.incoming(status=Status.CLOSED, year=2025, dated_on=date(2025, 12, 1))
        letter = self.create()
        for chosen in (str(linked.pk), str(archived.pk), str(letter.pk), str(uuid.uuid4()), "17"):
            with self.subTest(chosen=chosen):
                before = Engagement.objects.count(), AuditEvent.objects.count()
                response = self.post_form(commission=chosen)
                self.assertEqual(dict(response.context["form"].errors), {"commission": [UNKNOWN]})
                self.assertEqual((Engagement.objects.count(), AuditEvent.objects.count()), before)
                with self.assertRaises(ValidationError) as caught, transaction.atomic():
                    link_commission(self.engagement, chosen, actor=self.director)
                self.assertEqual(caught.exception.message_dict, {"commission": [UNKNOWN]})

    def test_link_needs_the_right_to_see_and_approve(self):
        hidden, mine = self.commission(actor=self.director), self.commission()
        with self.assertRaises(ValidationError), transaction.atomic():
            link_commission(self.engagement, hidden.pk, actor=self.preparer)
        with self.assertRaises(Exception) as caught, transaction.atomic():
            link_commission(self.engagement, mine.pk, actor=self.preparer)
        self.assertEqual(type(caught.exception).__name__, "PermissionDenied")
        self.assertFalse(Entry.objects.filter(is_commission=True).exists())

    def test_created_event_has_no_text(self):
        for typed in ("", "نص بيدي 9/1/245"):
            received = self.commission()
            engagement = self.created(received, commission_ref=typed)
            event = AuditEvent.objects.get(event_code="engagement_created", object_id=str(engagement.pk))
            self.assertEqual(event.detail["related_entry_id"], str(received.pk))
            self.assertNotIn("commission_ref", event.detail)
            linked = AuditEvent.objects.get(event_code="entry_commission_linked", object_id=str(received.pk))
            self.assertEqual(linked.detail["engagement_id"], str(engagement.pk))
            self.assertNoLeak(json.dumps([event.detail, linked.detail], ensure_ascii=False))

    def test_failure_creates_no_engagement(self):
        received = self.commission()
        for target in ("apps.engagements.views.link_commission", "apps.engagements.views.record_commission"):
            before = Engagement.objects.count(), AuditEvent.objects.count(), EngagementMember.objects.count()
            with self.subTest(target), mock.patch(target, side_effect=ValidationError("خطأ مفتعل")):
                response = self.post_form(commission=str(received.pk))
            self.assertContains(response, "خطأ مفتعل")
            self.assertEqual((Engagement.objects.count(), AuditEvent.objects.count(), EngagementMember.objects.count()), before)
            entry = self.fresh(received)
            self.assertEqual((entry.engagement, entry.is_commission), (None, False))

    def test_reference_comes_from_the_locked_row(self):
        """رُفع تصنيف الوارد بعد فحص النموذج وقبل قفله: المرجع من الصف المقفل."""
        received = self.commission()
        real = link_commission

        def raise_first(*args, **kwargs):
            Entry.objects.filter(pk=received.pk).update(classification="top_secret")
            return real(*args, **kwargs)

        with mock.patch("apps.engagements.views.link_commission", side_effect=raise_first):
            engagement = self.created(received)
        self.assertEqual(engagement.commission_ref, NEUTRAL_REFERENCE)

    def test_rows_are_saved_before_the_first_event(self):
        received = self.commission()
        with CaptureQueriesContext(connection) as captured:
            self.created(received)
        assert_rows_locked_before_first_event(self, captured)


class ReferenceInLettersTests(CommissionTestCase):
    def test_draft_keeps_the_field_and_shows_the_value(self):
        received, engagement = self.commissioned()
        entry = self.draft(engagement=engagement)
        self.assertIn(FIELD, entry.body)
        self.assertNoLeak(entry.body)
        self.assertTrue(entry.defers_commission_ref)
        self.assertIn(TEXT, entry.printed_body)
        for user in (self.director, self.member_auditor):
            EngagementMember.objects.get_or_create(engagement=engagement, user=self.member_auditor)
            page = self.page(user, entry)
            self.assertContains(page, TEXT)
            self.assertNotContains(page, FIELD)
        self.preview(entry, self.director)
        self.assertIn(TEXT, self.printed()[0].body)

    def test_top_secret_text_is_neutral_everywhere(self):
        received, engagement = self.commissioned(classification="top_secret", subject="موضوع محجوب")
        entry = self.draft(engagement=engagement)
        self.add_member(engagement, self.member_auditor)
        for prefix in PREFIXES:
            detail = prefix + reverse("engagements:engagement_detail", args=[engagement.pk])
            for url in (detail, detail + "?tab=letters", prefix + reverse("correspondence:entry_detail", args=[entry.pk])):
                with self.subTest(url=url):
                    html = self.as_user(self.member_auditor).get(url).content.decode()
                    self.assertNoLeak(html)
                    self.assertNotIn("موضوع محجوب", html)
                    self.assertNotIn(received.reference, html)
        self.assertContains(self.as_user(self.member_auditor).get(detail), NEUTRAL_REFERENCE)
        self.assertIn(NEUTRAL_REFERENCE, entry.printed_body)
        events = AuditEvent.objects.filter(event_code__in=["engagement_created", "entry_commission_linked", "outgoing_created"])
        self.assertNoLeak(json.dumps([event.detail for event in events], ensure_ascii=False))

    def test_numbering_freezes_reference_text(self):
        received, engagement = self.commissioned()
        entry = self.submitted(self.draft(engagement=engagement), self.director)
        before = outgoing.content_fingerprint(self.fresh(entry))
        approved = self.fresh(self.approve(entry))
        self.assertEqual((approved.commission_source, approved.defers_commission_ref), (received, False))
        self.assertIn(TEXT, approved.body)
        self.assertNotIn("{", approved.body)
        content, draft = self.printed()
        self.assertEqual((content.body, draft), (approved.body, False))
        self.assertEqual(outgoing.content_fingerprint(approved), before)
        self.assertEqual(self.events("outgoing_approved").last().detail["fingerprint"], before)
        Engagement.objects.filter(pk=engagement.pk).update(commission_ref="غيره")
        self.assertEqual(self.shown(approved), (approved.addressee, approved.subject, approved.body))

    def test_source_is_kept_only_for_a_letter_that_carries_the_field(self):
        received, engagement = self.commissioned()
        entry = self.draft(engagement=engagement)
        self.update(entry, self.division_head, body="بلا مرجع.")
        self.assertIsNone(self.fresh(self.approve(self.submitted(entry, self.division_head))).commission_source)
        manual = self.approved_start(self.started())
        self.assertIsNone(self.fresh(manual).commission_source)
        scheduled = self.approved_start(self.started(self.scheduled()))
        self.assertEqual((self.fresh(scheduled).commission_source, self.fresh(scheduled).defers_commission_ref), (None, False))

    def test_title_containing_field_text_is_printed_literally(self):
        name = "قسم {مرجع_التكليف} {{مرجع_التكليف}} }{ {"
        reference = "كتاب {اسم_الجهة} {{ }} 7"
        AuditableEntity.objects.filter(pk=self.entity.pk).update(name_ar=name)
        self.engagement = self.started(title_ar=name, commission_ref=reference)
        texts = {part: "{عنوان_المهمة}{مرجع_التكليف}{عنوان_المهمة}{رقم_المهمة}" for part in PARTS}
        self.activate_new_version(**texts)
        number = templating.printed_engagement_number(self.engagement)
        expected = f"{name}{reference}{name}{number}"
        entry = self.draft(engagement=self.engagement)
        self.assertEqual(self.shown(entry), (expected,) * 3)
        self.preview(entry, self.director)
        content = self.printed()[0]
        self.assertEqual((content.addressee, content.subject, content.body), (expected,) * 3)
        self.assertIsNone(outgoing.submit_problem(self.fresh(entry)))
        approved = self.fresh(self.approve(self.submitted(entry, self.director)))
        content = self.printed()[0]
        self.assertEqual((content.addressee, content.subject, content.body), (expected,) * 3)
        self.assertEqual((approved.addressee, approved.subject, approved.body), (expected,) * 3)
        self.assertEqual(self.shown(approved), (expected,) * 3)

    def test_unknown_or_unavailable_field_still_blocks(self):
        entry = self.draft(engagement=self.started())
        self.update(entry, self.division_head, body="نص {{اسم_الجهة}} و{كلمة} و" + FIELD)
        self.assertEqual(self.shown(entry)[2], "نص {اسم_الجهة} و{كلمة} وتكليف")
        self.assertIsNone(outgoing.submit_problem(self.fresh(entry)))
        for body in ("نص {اسم_الجهة}", "نص {{{اسم_الجهة}}}", "{{ {رقم_المهمة}"):
            with self.subTest(body=body):
                self.update(entry, self.division_head, body=body)
                self.assertIn("بلا قيمة", outgoing.submit_problem(self.fresh(entry)))
        scheduled = self.draft(engagement=self.started(self.scheduled()))
        self.update(scheduled, self.division_head, body="نص " + FIELD)
        self.assertIn("{مرجع_التكليف}", outgoing.submit_problem(self.fresh(scheduled)))
        self.assertIn(FIELD, self.shown(scheduled)[2])  # لا يُطبع فراغ مكانه
        general = self.create(self.director, engagement=self.engagement, body="نص " + FIELD)
        self.assertIn("{مرجع_التكليف}", outgoing.submit_problem(self.fresh(general)))

    def test_checks_run_on_the_printed_text(self):
        """رقم بطاقة لا يكتمل إلا بقيمة المرجع، ونص يطول بها."""
        half, rest = TEST_CARD[:8], TEST_CARD[8:]
        entry = self.draft(engagement=self.started(commission_ref=rest))
        with self.assertRaises(ValidationError):
            self.update(entry, self.division_head, body=f"{half}{FIELD}")
        Engagement.objects.filter(pk=self.engagement.pk).update(commission_ref="تكليف")
        self.update(entry, self.division_head, body=f"{half}{FIELD}")
        Engagement.objects.filter(pk=self.engagement.pk).update(commission_ref=rest)
        self.assertIn("رقم بطاقة", outgoing.submit_problem(self.fresh(entry)))
        Engagement.objects.filter(pk=self.engagement.pk).update(commission_ref="ت")
        self.update(entry, self.division_head, subject="س" * 480 + FIELD, body="نص")
        self.assertIsNone(outgoing.submit_problem(self.fresh(entry)))
        Engagement.objects.filter(pk=self.engagement.pk).update(commission_ref="ت" * 30)
        self.assertIn("أطول", outgoing.submit_problem(self.fresh(entry)))

    def test_older_draft_is_unchanged(self):
        body = "استناداً إلى التكليف (9/1/245 في 2026/12/03) {{نص}} و{كلمة}."
        self.engagement = self.started()
        entry = self.system_letter(body=body, subject="م {{ ب", addressee="جهة }} ج")
        texts = ("جهة }} ج", "م {{ ب", body)
        self.assertEqual(self.shown(entry), texts)
        self.preview(entry, self.director)
        content = self.printed()[0]
        self.assertEqual((content.addressee, content.subject, content.body), texts)
        approved = self.fresh(self.approve(self.submitted(entry)))
        self.assertEqual((approved.addressee, approved.subject, approved.body), texts)
        self.assertIsNone(approved.commission_source)
        old = self.system_letter(body="نص " + FIELD, engagement=self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS)))
        self.assertIn(FIELD, self.shown(old)[2])
        self.assertIn("{مرجع_التكليف}", outgoing.submit_problem(old))

    def test_refill_moves_an_older_draft_to_the_field(self):
        self.engagement = self.started()
        entry = self.system_letter()
        self.refill(entry)
        entry = self.fresh(entry)
        self.assertTrue(entry.defers_commission_ref)
        self.assertIn(FIELD, entry.body)
        self.assertIn("(تكليف)", entry.printed_body)

    def test_fingerprint_follows_the_shown_value(self):
        _received, engagement = self.commissioned()
        entry = self.draft(engagement=engagement)
        seen = seen_now(entry)
        Engagement.objects.filter(pk=engagement.pk).update(commission_ref="غيره")
        self.assertNotEqual(seen_now(entry)["seen_fingerprint"], seen["seen_fingerprint"])
        self.assertRefused(self.call, "submit", entry, actor=self.director, **seen)

    def test_editor_names_and_explains_the_field(self):
        _received, engagement = self.commissioned()
        entry = self.draft(engagement=engagement)
        for prefix, words in (("", "يُملأ من المهمة"), ("/en", "This is filled in from the engagement")):
            with self.subTest(prefix=prefix):
                url = prefix + reverse("correspondence:letter_edit", args=[entry.pk])
                page = self.as_user(self.director).get(url).content.decode()
                self.assertGreaterEqual(page.count(FIELD), 2)  # في النص وفي شرحه
                self.assertIn(words, page)
                self.assertIn(TEXT, page)
        general = self.as_user(self.director).get(reverse("correspondence:letter_edit", args=[self.create(self.director).pk]))
        self.assertNotContains(general, "يُملأ من المهمة")


class RaiseTests(CommissionTestCase):
    def test_raise_replaces_in_engagement_and_drafts(self):
        received, engagement = self.commissioned()
        entry = self.draft(engagement=engagement)
        with CaptureQueriesContext(connection) as captured:
            self.raise_level(received)
        assert_rows_locked_before_first_event(self, captured)
        self.assertEqual(self.reference(engagement), NEUTRAL_REFERENCE)
        self.assertIn(NEUTRAL_REFERENCE, self.shown(entry)[2])
        self.assertNoLeak("".join(self.shown(entry)))
        self.preview(entry, self.director)
        self.assertNoLeak(self.printed()[0].body)
        self.add_member(engagement, self.member_auditor)
        self.assertNoLeak(self.page(self.member_auditor, entry).content.decode())
        event = self.events("entry_reclassified").get(object_id=str(received.pk))
        self.assertEqual(
            {name: event.detail[name] for name in ("reference_replaced", "affected_drafts", "affected_letters")},
            {"reference_replaced": True, "affected_drafts": 1, "affected_letters": 0},
        )
        events = AuditEvent.objects.filter(created_at__gte=event.created_at)
        self.assertNoLeak(json.dumps([row.detail for row in events], ensure_ascii=False))
        # مسودة أُنشئت بعد الرفع محايدة أيضاً
        self.call("delete_draft", entry, actor=self.director)
        self.assertNoLeak(self.draft(engagement=engagement).printed_body)

    def test_raise_returns_pending_and_clears_review(self):
        received, engagement = self.commissioned()
        entry = self.draft(engagement=engagement)
        self.update(entry, self.director, body="استناداً إلى " + FIELD)
        self.submitted(entry, self.director, reviewer=self.deputy)
        self.call("review", entry, actor=self.deputy)
        participants = self.participants(entry)
        entries.reclassify(received.pk, "top_secret", "limited_distribution", actor=self.preparer, ip=IP)
        self.assertUnreviewedDraft(entry)
        self.assertEqual(self.participants(entry), participants)
        self.assertNotIn(self.preparer, self.participants(entry))
        event = self.events("outgoing_returned").get(object_id=str(entry.pk))
        self.assertEqual((event.actor, event.detail["related_entry_id"]), (self.preparer, str(received.pk)))
        self.assertNoLeak(json.dumps(event.detail, ensure_ascii=False))
        self.assertNotEqual(self.fresh(entry).return_reason, "")
        self.assertEqual(self.fresh(entry).classification, "secret")  # المسودة لا تحمل المرجع فلا تُرفع

    def test_raise_restricts_approved_letters_and_keeps_hash(self):
        received, engagement = self.commissioned()
        letter = self.approved_start(engagement)
        self.sign(letter, self.director)
        self.add_member(engagement, self.member_auditor)
        self.assertIn("member_auditor", self.who_sees(letter))
        before, original = self.fresh(letter), self.original(letter)
        self.raise_level(received)
        after = self.fresh(letter)
        self.assertEqual((after.classification, after.circulation_scope), ("top_secret", before.circulation_scope))
        self.assertEqual((after.body, after.status, after.number), (before.body, before.status, before.number))
        self.assertEqual(self.original(letter).sha256, original.sha256)
        self.assertEqual(outgoing.content_fingerprint(after), outgoing.content_fingerprint(before))
        self.assertNotIn("member_auditor", self.who_sees(letter))
        event = self.events("entry_reclassified").get(object_id=str(letter.pk))
        self.assertEqual((event.detail["follows_commission"], event.detail["related_entry_id"]), (True, str(received.pk)))
        event = self.events("entry_reclassified").get(object_id=str(received.pk))
        self.assertEqual((event.detail["affected_drafts"], event.detail["affected_letters"]), (0, 1))

    def test_cancellation_letter_follows_the_letter_it_names(self):
        received, engagement = self.commissioned()
        _start, cancellation = self.cancelled_with_letter(engagement)
        self.raise_level(received)
        self.assertEqual(self.fresh(cancellation).classification, "top_secret")

    def test_letter_that_is_also_a_reply_is_changed_once(self):
        received, engagement = self.commissioned()
        entry = self.draft(engagement=engagement)
        self.reply(entry, received, actor=self.director)
        self.submitted(entry, self.director)
        self.raise_level(received)
        entry = self.fresh(entry)
        self.assertEqual((entry.status, entry.classification), (Status.DRAFT, "top_secret"))
        self.assertEqual(self.events("entry_reclassified").filter(object_id=str(entry.pk)).count(), 1)
        self.assertNoLeak(entry.printed_body)

    def test_message_names_only_visible_letters(self):
        received, engagement = self.commissioned()
        letter = self.approved_start(engagement)
        number = letter.reference
        self.assertFalse(services.visible_entries(self.preparer).filter(pk=letter.pk).exists())
        other, second = self.commissioned()
        shown = self.approved_start(second)
        message = self.raised_message(received, self.preparer)  # سجّل الوارد ولا يرى الكتاب
        self.assertNotIn(number, message)
        self.assertNotIn("كتاب آخر", message)
        message = self.raised_message(other)
        self.assertIn(shown.reference, message)
        self.assertNotIn(number, message)
        self.assertNotIn(shown.reference, self.raised_message(self.commission()))

    def test_edited_draft_keeps_edits_and_loses_reference(self):
        received, engagement = self.commissioned()
        entry = self.draft(engagement=engagement)
        edited = "فقرة كتبتها.\n" + self.fresh(entry).body + "\nوفقرة أخرى."
        self.update(entry, self.division_head, body=edited, subject="موضوع بصياغتي")
        self.assertIn(TEXT, self.shown(entry)[2])
        self.raise_level(received)
        now = self.fresh(entry)
        self.assertEqual((now.body, now.subject), (edited, "موضوع بصياغتي"))
        self.assertEqual(now.printed_body, edited.replace(FIELD, NEUTRAL_REFERENCE))

    def test_numbered_letter_follows_its_source_after_relink(self):
        received, engagement = self.commissioned()
        letter = self.approved_start(engagement)
        self.link(received, self.engagement)
        self.assertEqual(self.fresh(letter).classification, "secret")
        self.raise_level(received)
        self.assertEqual(self.fresh(letter).classification, "top_secret")
        self.assertEqual(self.reference(self.engagement), "تكليف")  # مهمة رُبط بها ولم يكلّفها

    def test_lowering_does_not_restore(self):
        received, engagement = self.commissioned()
        letter = self.approved_start(engagement)
        self.raise_level(received)
        entries.reclassify(received.pk, "secret", "limited_distribution", actor=self.director, ip=IP)
        self.assertEqual(self.reference(engagement), NEUTRAL_REFERENCE)
        self.assertEqual(self.fresh(letter).classification, "top_secret")

    def test_raising_again_touches_nothing_already_neutral(self):
        received, engagement = self.commissioned()
        self.raise_level(received)
        entries.reclassify(received.pk, "secret", "limited_distribution", actor=self.director, ip=IP)
        entry = self.submitted(self.draft(engagement=engagement), self.director)
        self.raise_level(received)
        self.assertEqual(self.fresh(entry).status, Status.PENDING)
        event = self.events("entry_reclassified").filter(object_id=str(received.pk)).last()
        self.assertFalse(event.detail["reference_replaced"])

    def test_raise_below_top_secret_replaces_nothing(self):
        received, engagement = self.commissioned(classification="restricted")
        self.raise_level(received, "secret")
        self.assertEqual(self.reference(engagement), TEXT)

    def test_a_failure_keeps_everything(self):
        received, engagement = self.commissioned()
        letter = self.approved_start(engagement)
        with mock.patch("apps.correspondence.entries.record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.raise_level(received)
        self.assertEqual(self.reference(engagement), TEXT)
        self.assertEqual({self.fresh(letter).classification, self.fresh(received).classification}, {"secret"})

    def test_changed_link_during_the_action_is_refused(self):
        """قُرئ الوارد قبل ربطه تكليفاً، فلم تُقفل مهمته."""
        received = self.commission()
        real = entries._locked_followers

        engagement = self.engagement

        def locked(user, entry_id, **filters):
            Entry.objects.filter(pk=received.pk, is_commission=False).exists()
            with mock.patch.object(Entry, "_refuse_change_after_number"):
                row = Entry.objects.get(pk=entry_id)
                row.engagement, row.is_commission = engagement, True
                row.save()
            return row

        for action in (lambda: self.raise_level(received), lambda: self.link(received, None)):
            with mock.patch("apps.correspondence.entries.locked_entry", side_effect=locked):
                with self.assertRaisesMessage(ValidationError, "أعد المحاولة"), transaction.atomic():
                    action()
            self.assertFalse(self.fresh(received).is_commission)
        self.assertIs(entries._locked_followers, real)


class LoweringTests(CommissionTestCase):
    """خفض كتاب طُبع فيه مرجع وارد ما زال «سري للغاية»."""

    def setUp(self):
        super().setUp()
        self.incoming, self.about = self.commissioned()

    def set_level(self, entry, classification, scope="limited_distribution", actor=None):
        return entries.reclassify(entry.pk, classification, scope, actor=actor or self.director, ip=IP)

    def assertPinned(self, letter):
        for level in ("public", "restricted", "secret"):
            with self.subTest(level), self.assertRaisesMessage(ValidationError, "مرجع تكليف مقيَّد"):
                self.set_level(letter, level)
        self.assertEqual(self.fresh(letter).classification, "top_secret")

    def test_not_below_top_secret_while_the_incoming_is(self):
        letter = self.approved_start(self.about)
        self.add_member(self.about, self.member_auditor)
        self.raise_level(self.incoming)
        before = self.events("entry_reclassified").count()
        self.assertPinned(letter)
        self.assertEqual(self.events("entry_reclassified").count(), before)
        self.assertNotIn("member_auditor", self.who_sees(letter))
        # وفك ربط الوارد بالمهمة لا يغيّر ما طُبع
        self.link(self.incoming, None)
        self.assertPinned(letter)

    def test_page_opened_before_the_raise(self):
        letter = self.approved_start(self.about)
        self.raise_level(self.incoming)
        stale = {"classification": "secret", "circulation_scope": "internal"}
        for prefix, text in (("", "مرجع تكليف مقيَّد"), ("/en", "restricted directive reference")):
            with self.subTest(prefix):
                url = prefix + reverse("correspondence:entry_reclassify", args=[letter.pk])
                response = self.as_user(self.director).post(url, stale, follow=True)
                message = " ".join(str(message) for message in response.context["messages"])
                self.assertIn(text, message)
                self.assertNotIn(self.incoming.reference, message)
                self.assertNoLeak(message)
        after = self.fresh(letter)
        self.assertEqual((after.classification, after.circulation_scope), ("top_secret", "limited_distribution"))

    def test_circulation_alone_changes(self):
        letter = self.approved_start(self.about)
        self.raise_level(self.incoming)
        for scope in ("internal", "limited_distribution"):
            self.set_level(letter, "top_secret", scope)
            after = self.fresh(letter)
            self.assertEqual((after.classification, after.circulation_scope), ("top_secret", scope))

    def test_circulation_of_a_letter_with_a_typed_reference(self):
        """كُتب المرجع باليد فوق وارد «سري للغاية»: الكتاب «سري»، فتداوله وحده يتغيّر، وتصنيفه لا ينزل."""
        received = self.commission(classification="top_secret")
        engagement = self.started(self.created(received, commission_ref="نص بيدي"))
        letter = self.approved_start(engagement)
        self.assertEqual((letter.classification, letter.commission_source), ("secret", received))
        for scope in ("internal", "limited_distribution"):
            self.set_level(letter, "secret", scope)
            after = self.fresh(letter)
            self.assertEqual((after.classification, after.circulation_scope), ("secret", scope))
        for level in ("restricted", "public"):
            with self.subTest(level), self.assertRaisesMessage(ValidationError, "مرجع تكليف مقيَّد") as caught:
                self.set_level(letter, level)
            self.assertNotIn("سري للغاية", caught.exception.messages[0])  # ليس كذلك أصلاً
        self.set_level(letter, "top_secret")
        self.assertPinned(letter)

    def test_allowed_once_the_incoming_is_lowered(self):
        letter = self.approved_start(self.about)
        self.raise_level(self.incoming)
        self.set_level(self.incoming, "secret")
        self.set_level(letter, "secret")
        self.assertEqual(self.fresh(letter).classification, "secret")
        self.raise_level(self.incoming)
        self.assertEqual(self.fresh(letter).classification, "top_secret")
        self.assertPinned(letter)

    def test_reply_to_another_incoming_answers_to_both(self):
        draft, other = self.draft(engagement=self.about), self.received()
        self.reply(draft, other, actor=self.director)
        letter = self.approve(self.submitted(draft, self.director))
        self.raise_level(self.incoming)
        self.assertPinned(letter)
        self.raise_level(other)
        self.set_level(self.incoming, "secret")
        with self.assertRaisesMessage(ValidationError, "لا يقل تصنيف الرد"):
            self.set_level(letter, "secret")
        self.set_level(other, "secret")
        self.set_level(letter, "secret")

    def test_cancellation_letter_stays_with_its_start_letter(self):
        start, cancellation = self.cancelled_with_letter(self.about)
        self.raise_level(self.incoming)
        self.assertPinned(start)
        with self.assertRaises(ValidationError):
            self.set_level(cancellation, "secret")
        self.assertEqual(self.fresh(cancellation).classification, "top_secret")

    def test_number_taken_during_the_action_is_refused(self):
        """الكتاب أخذ مصدره بعد أن قُرئ بلا قفل: لا يُحكم عليه بوارد لم يُقفل."""
        letter = self.approved_start(self.about)
        self.raise_level(self.incoming)
        stale = Entry.objects.get(pk=letter.pk)
        stale.commission_source_id = None
        with mock.patch.object(entries, "get_object_or_404", return_value=stale):
            with self.assertRaisesMessage(ValidationError, "تغيّرت ارتباطات القيد"):
                self.set_level(letter, "secret")
        self.assertEqual(self.fresh(letter).classification, "top_secret")


class UnlinkTests(CommissionTestCase):
    def test_unlink_clears_reference_too(self):
        for target in (None, self.engagement):
            with self.subTest(target=target):
                received, engagement = self.commissioned()
                pending = self.submitted(self.draft(engagement=engagement), self.director)
                participants = self.participants(pending)
                with CaptureQueriesContext(connection) as captured:
                    self.link(received, target)
                assert_rows_locked_before_first_event(self, captured)
                entry = self.fresh(received)
                self.assertEqual((entry.engagement, entry.is_commission), (target, False))
                self.assertEqual(self.reference(engagement), NEUTRAL_REFERENCE)
                self.assertUnreviewedDraft(pending)
                self.assertEqual(self.participants(pending), participants)
                self.assertNoLeak(self.shown(pending)[2])
                event = self.events("entry_linked").filter(object_id=str(received.pk)).get()
                self.assertEqual((event.detail["reference_replaced"], event.detail["affected_drafts"]), (True, 1))
                self.assertNoLeak(json.dumps(event.detail, ensure_ascii=False))

    def test_unlink_leaves_numbered_letters(self):
        received, engagement = self.commissioned()
        letter = self.approved_start(engagement)
        self.link(received, None)
        entry = self.fresh(letter)
        self.assertEqual((entry.classification, entry.commission_source), ("secret", received))
        self.assertIn(TEXT, entry.body)

    def test_unlinked_incoming_is_offered_again(self):
        received, engagement = self.commissioned()
        self.link(received, None)
        self.assertIn(received, commission_choices(self.director))
        self.assertEqual(self.created(received).commission_ref, TEXT)

    def test_only_approvers_unlink(self):
        received, _engagement = self.commissioned()
        with self.assertRaises(Exception) as caught:
            self.link(received, None, actor=self.preparer)
        self.assertEqual(type(caught.exception).__name__, "PermissionDenied")

    def test_plain_link_leaves_the_reference(self):
        received = self.commission()
        self.link(received, self.engagement)
        self.assertFalse(self.fresh(received).is_commission)
        self.link(received, None)
        self.assertEqual(self.reference(self.engagement), "تكليف")
        self.assertNotIn("reference_replaced", self.events("entry_linked").last().detail)


class WarningTests(CommissionTestCase):
    """زوال المرجع بلا رجعة يُذكر قبل الفك والرفع وبعد الفك."""

    BADGE = {"": ">وارد مكلِّف</span>", "/en": ">Directive letter</span>"}
    WARNING = {"": "يزيل مرجع التكليف من المهمة", "/en": "removes the directive reference from the engagement"}
    REMOVED = {"": "أُزيل مرجع التكليف", "/en": "The directive reference was removed"}

    def forms(self, entry, prefix="", user=None):
        """(الصفحة، نص نموذج الربط، نص نموذج التصنيف)."""
        page = self.as_user(user or self.director).get(prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
        html = page.content.decode()
        parts = [html.split(reverse(f"correspondence:{name}", args=[entry.pk]))[1:] for name in ("entry_link", "entry_reclassify")]
        return page, *(part[0].split("</form>")[0] if part else "" for part in parts)

    def test_page_tells_what_the_commission_loses(self):
        received, _engagement = self.commissioned()
        plain = self.commission()
        self.link(plain, self.engagement)
        for prefix in PREFIXES:
            with self.subTest(prefix=prefix):
                page, link, reclassify = self.forms(received, prefix)
                self.assertContains(page, self.BADGE[prefix], count=1)
                self.assertIn(self.WARNING[prefix], link)
                self.assertIn(self.WARNING[prefix], reclassify)
                self.assertIn('aria-describedby="link_engagement_helptext"', link)
                page, link, reclassify = self.forms(plain, prefix)
                self.assertNotContains(page, self.BADGE[prefix])
                self.assertNotIn(self.WARNING[prefix], link + reclassify)

    def test_no_warning_where_nothing_is_lost(self):
        """المرجع محايد من قبل، أو القيد «سري للغاية» فلا يُرفع."""
        neutral, _engagement = self.commissioned(classification="top_secret")
        page, link, reclassify = self.forms(neutral)
        self.assertContains(page, self.BADGE[""], count=1)
        self.assertNotIn(self.WARNING[""], link + reclassify)
        typed = self.commission(classification="top_secret")
        self.created(typed, commission_ref="نص بيدي")
        _page, link, reclassify = self.forms(typed)
        self.assertIn(self.WARNING[""], link)
        self.assertNotIn(self.WARNING[""], reclassify)

    def test_registrar_is_warned_before_raising(self):
        received, _engagement = self.commissioned()
        _page, link, reclassify = self.forms(received, user=self.preparer)
        self.assertEqual(link, "")  # تغيير الربط للمدير ومعاونه
        self.assertIn(self.WARNING[""], reclassify)

    def test_unlink_message_says_the_reference_is_gone(self):
        for prefix in PREFIXES:
            for target in (None, self.engagement):
                with self.subTest(prefix=prefix, target=target):
                    received, _engagement = self.commissioned()
                    self.assertIn(self.REMOVED[prefix], self.linked_message(received, target, prefix))
                    self.assertNotIn(self.REMOVED[prefix], self.linked_message(received, None, prefix))
        neutral, _engagement = self.commissioned(classification="top_secret")
        self.assertNotIn(self.REMOVED[""], self.linked_message(neutral, None))

    def linked_message(self, entry, engagement, prefix=""):
        url = prefix + reverse("correspondence:entry_link", args=[entry.pk])
        response = self.as_user(self.director).post(url, {"engagement": engagement.pk if engagement else ""}, follow=True)
        text = " ".join(str(message) for message in response.context["messages"])
        self.assertTrue(text)
        self.assertNoLeak(text)
        return text


class ModelTests(CommissionTestCase):
    def refused(self, entry, **values):
        for field, value in values.items():
            setattr(entry, field, value)
        with self.assertRaises((IntegrityError, ValidationError)), transaction.atomic():
            entry.save()

    def test_commission_is_an_incoming_of_an_unscheduled_engagement(self):
        received = self.commission()
        self.refused(self.fresh(received), is_commission=True)
        self.refused(self.fresh(received), is_commission=True, engagement=self.scheduled())
        self.refused(self.create(), is_commission=True, engagement=self.engagement)
        first, second = self.commission(), self.commission()
        link_commission(self.engagement, first.pk, actor=self.director)
        self.refused(self.fresh(second), is_commission=True, engagement=self.engagement)

    def test_queryset_update_never_writes_the_link(self):
        received, engagement = self.commissioned()
        letter = self.approved_start(engagement)
        for row, values in (
            (received, {"engagement": None}),
            (received, {"is_commission": False}),
            (self.commission(), {"is_commission": True}),
            (letter, {"commission_source": None}),
            (letter, {"defers_commission_ref": True}),
            (self.create(), {"commission_source": received}),
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Entry.objects.filter(pk=row.pk).update(**values)

    def test_source_and_flag_are_frozen_with_the_number(self):
        received, engagement = self.commissioned()
        letter = self.approved_start(engagement)
        self.refused(self.fresh(letter), commission_source=None)
        self.refused(self.fresh(letter), commission_source=self.commission())
        self.refused(self.fresh(letter), defers_commission_ref=True)
        self.refused(self.create(), commission_source=received)  # غير مرقّم
        self.refused(self.create(), commission_source=self.create())
        self.refused(self.create(), defers_commission_ref=True)  # بلا مهمة

    def test_start_and_cancellation_letters_keep_their_engagement(self):
        _received, engagement = self.commissioned()
        start, cancellation = self.cancelled_with_letter(engagement)
        for entry in (start, cancellation):
            self.assertRefused(self.link, entry, self.engagement)

    def test_templating_is_lossless(self):
        reference = "م{ر}{{ج}}ع"
        now = {templating.COMMISSION_REF: reference}
        for value in ("", "{", "}", "{{", "}}", "{}", "}{", "{{{", "{مرجع_التكليف}", "{{مرجع_التكليف}}", "أ{مرجع_التكليف", "مرجع_التكليف}"):
            for text in ("{عنوان_المهمة}", "{عنوان_المهمة}{مرجع_التكليف}", "{مرجع_التكليف}{عنوان_المهمة}", "{عنوان_المهمة}{مرجع_التكليف}{عنوان_المهمة}", "{{عنوان_المهمة}}", "}{{مرجع_التكليف}}{"):
                values = {"عنوان_المهمة": value, "مرجع_التكليف": reference}
                with self.subTest(value=value, text=text):
                    stored = templating.fill_deferring(text, values)
                    self.assertEqual(templating.render(stored, now), templating.fill(text, values))
                    self.assertEqual(templating.carries_reference(stored), "{مرجع_التكليف}" in text)
                    self.assertIsNone(templating.unfilled_deferring([stored], now))


class AuditLogTests(AuditLogIsolationTestCase):
    """`engagement_created` يذكر واردها المكلِّف، فتُحجب تفاصيله عمن لا يراه ولو رأى المهمة."""

    def setUp(self):
        super().setUp()
        self.received = self.register(their_number=THEIRS, their_date=ON, actor=self.registrar)
        url = reverse("engagements:engagement_create")
        self.as_user(self.director).post(url, form_data(self.entity, commission=str(self.received.pk)))
        self.made = Engagement.objects.get(title_ar="مهمة بتكليف")
        self.event = AuditEvent.objects.get(event_code="engagement_created", object_id=str(self.made.pk))

    def assertHiddenFrom(self, user, hidden):
        for lang, message in HIDDEN.items():
            for dialog in (False, True):
                with self.subTest(user=user.username, lang=lang, dialog=dialog):
                    page = self.detail(user, self.event, lang, dialog)
                    (self.assertIn if hidden else self.assertNotIn)(message, page)
                    (self.assertNotIn if hidden else self.assertIn)(str(self.received.pk), page)
            row = next(row for row in self.exported(user, lang) if row[OBJECT_ID] == str(self.made.pk))
            self.assertEqual(row[DETAIL] == message, hidden)
            self.assertEqual(str(self.received.pk) in row[DETAIL], not hidden)

    def test_created_event_is_hidden_without_the_incoming(self):
        self.assertHiddenFrom(self.sysadmin, True)
        self.assertHiddenFrom(self.other_head, True)  # لا يرى المهمة ولا الوارد
        self.assertHiddenFrom(self.director, False)
        # مسؤول الشعبة يرى المهمة وواردها، ثم يرى المهمة وحدها
        self.assertHiddenFrom(self.division_head, False)
        self.call("reclassify", self.received, "top_secret", "limited_distribution", actor=self.director)
        self.assertTrue(services.visible_entries(self.division_head).filter(pk=self.received.pk).count() == 0)
        self.assertHiddenFrom(self.division_head, True)
        self.assertHiddenFrom(self.reviewer, False)  # سجّل الوارد ولا يرى المهمة

    def test_letter_event_is_hidden_without_the_incoming(self):
        Engagement.objects.filter(pk=self.made.pk).update(status=EngagementStatus.IN_PROGRESS, started_at=self.event.created_at)
        entry = services.create_start_draft(self.made.pk, actor=self.director, ip=IP)
        outgoing.submit(entry.pk, actor=self.director, ip=IP, **seen_now(entry))
        self.call("reclassify", self.received, "top_secret", "limited_distribution", actor=self.director)
        self.event = AuditEvent.objects.get(event_code="outgoing_returned", object_id=str(entry.pk))
        self.assertTrue(services.visible_entries(self.division_head).filter(pk=entry.pk).exists())
        page = self.detail(self.division_head, self.event)
        self.assertIn(HIDDEN["ar"], page)
        self.assertNotIn(str(self.received.pk), page)
        self.assertIn(str(self.received.pk), self.detail(self.director, self.event))
