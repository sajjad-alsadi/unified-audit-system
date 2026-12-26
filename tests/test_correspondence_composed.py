"""الكتاب المحرَّر: كتابته ومعاينته واعتماده بملف مجمّد (docs/specs/correspondence.md §5 و§6.3 و§7 و§11)."""
import hashlib
import io
import json
import re
import shutil
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock, skipUnless

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.http import Http404
from django.test import TransactionTestCase, override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from pypdf import PdfReader

from apps.accounts.models import Division, RolePermission
from apps.auditlog.models import AuditEvent
from apps.correspondence import files, letters, outgoing, template_versions
from apps.correspondence.engagement_letters import create_start_draft, engagement_cancelled
from apps.correspondence.letters import LetterPdfError
from apps.correspondence.models import (
    MAX_BODY_LENGTH,
    Classification,
    Direction,
    Entry,
    EntryFile,
    FileRole,
    Issuer,
    Kind,
    Purpose,
    RegisterCounter,
    Status,
    TemplateKey,
    TemplateStatus,
    TemplateVersion,
)
from apps.correspondence.numbering import today
from apps.correspondence.templating import fill
from apps.engagements.models import Engagement, EngagementStatus
from apps.notifications.models import Event, Notification
from apps.reports.pdf import weasyprint_available
from tests import test_correspondence_outgoing_views as outgoing_views
from tests.base import assert_rows_locked_before_first_event, make_user, open_register, race
from tests.test_correspondence_files import TEST_CARD, note
from tests.test_correspondence_outgoing import IP, STALE, OutgoingTestCase, letter_data, other_pdf

BODY = "نود إعلامكم بموعد الزيارة.\nنرجو تهيئة الكشوفات."
PDF = b"%PDF-1.7 generated"
RENDER = "apps.correspondence.outgoing.render_letter_pdf"
real_pdf = skipUnless(weasyprint_available(), "WeasyPrint (pango) unavailable")


class ComposedMixin:
    """`create` هنا كتاب عام، فتعمل عليه مساعدات دورة الصادر كلها؛ و`ready` هو الصادر الجاهز. والتوليد وهمي إلا في `RealPdfTests`."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch(RENDER, return_value=PDF)
        self.render = patcher.start()
        self.addCleanup(patcher.stop)

    def create(self, actor=None, **fields):
        return outgoing.create_general({**letter_data(), "body": BODY, **fields}, actor=actor or self.preparer, ip=IP)

    def ready(self, actor=None, **fields):
        return outgoing.create_ready(letter_data(**fields), other_pdf(), actor=actor or self.preparer, ip=IP, pan_attestation=True)

    def system_letter(self, **fields):
        """مسودة كما ينشئها النظام: بلا مشاركين، ولمهمة بدأت."""
        engagement = fields.get("engagement", self.engagement)
        if engagement and fields.get("kind", Kind.START) == Kind.START:
            Engagement.objects.filter(pk=engagement.pk, started_at=None).update(
                status=EngagementStatus.IN_PROGRESS, started_at=timezone.now()
            )
        return self.outgoing(
            **{
                "kind": Kind.START, "engagement": self.engagement, "signatory": self.director, "created_by": self.member_auditor,
                "addressee": "السيد مدير قسم الأمثلة المحترم", "body": BODY, **fields,
            }
        )

    def cancellation(self, start, **fields):
        """كتاب إلغاء لكتاب البدء، ومهمته ملغاة."""
        Engagement.objects.filter(pk=start.engagement_id).update(status=EngagementStatus.CANCELLED, cancelled_reason="سبب")
        return self.system_letter(kind=Kind.GENERAL, purpose=Purpose.CANCELLATION, refers_to=start, engagement=start.engagement, **fields)

    def submitted(self, entry, actor=None, **kwargs):
        return self.call("submit", entry, actor=actor or self.member_auditor, **kwargs)

    def preview(self, entry, actor=None):
        return outgoing.preview_letter(entry.pk, actor=actor or self.preparer, ip=IP)

    def printed(self):
        """محتوى آخر توليد: (LetterContent، هل بعلامة «مسودة»)."""
        call = self.render.call_args
        return call.args[0], call.kwargs["draft"]


class ComposedTestCase(ComposedMixin, OutgoingTestCase):
    pass


class LifecycleTests(ComposedTestCase):
    def test_general_letter_full_cycle(self):
        entry = self.fresh(self.create(self.member_auditor, engagement=self.engagement))
        self.assertEqual((entry.kind, entry.status, entry.body, entry.number), (Kind.GENERAL, Status.DRAFT, BODY, None))
        self.assertEqual((entry.signatory, entry.engagement), (self.director, self.engagement))
        self.assertEqual((entry.purpose, entry.template_version, entry.refers_to), ("", None, None))
        self.assertEqual(self.participants(entry), {self.member_auditor})
        self.update(entry, self.division_head, body="نص آخر.\r\nسطر ثانٍ.")
        self.assertEqual(self.fresh(entry).body, "نص آخر.\nسطر ثانٍ.")
        self.assertEqual(self.participants(entry), {self.member_auditor, self.division_head})
        self.assertFalse(self.stored())
        self.submitted(entry)
        entry = self.fresh(self.approve(entry))
        self.assertEqual((entry.status, entry.reference, entry.dated_on), (Status.APPROVED, "4/1/40", today()))
        content, draft = self.printed()
        self.assertFalse(draft)
        self.assertEqual((content.reference, content.dated_on, content.body), ("4/1/40", today(), entry.body))
        self.assertEqual(
            (content.addressee, content.subject, content.signatory_name, content.signatory_title),
            (entry.addressee, entry.subject, entry.signatory_name, entry.signatory_title),
        )
        self.assertEqual(entry.signatory_name, self.director.full_name)
        row = self.original(entry)
        self.assertEqual((files.read_verified(row), row.sha256, row.size_bytes), (PDF, hashlib.sha256(PDF).hexdigest(), len(PDF)))
        self.assertEqual((row.original_filename, row.content_type), (f"4-1-40-{today().year}.pdf", "application/pdf"))
        self.assertEqual((row.uploaded_by, self.stored()), (self.director, {row.file.name}))
        self.sign(entry, self.member_auditor)
        self.assertEqual(self.fresh(entry).status, Status.ISSUED)

    def test_creation_events_say_what_was_created(self):
        expected = {"kind": "general", "purpose": "", "template_version": None, "by_system": False}
        detail = self.events("outgoing_created").get(object_id=str(self.create().pk)).detail
        self.assertEqual({key: detail[key] for key in expected}, expected)
        ready = self.events("outgoing_created").get(object_id=str(self.ready().pk)).detail
        self.assertFalse({"kind", "purpose", "template_version", "by_system"} & set(ready))

    def test_generated_file_event_carries_hash_and_size_only(self):
        entry = self.approved()
        event = self.events("letter_file_generated").get()
        self.assertEqual((event.detail["sha256"], event.detail["size_bytes"]), (hashlib.sha256(PDF).hexdigest(), len(PDF)))
        self.assertEqual((event.object_id, event.detail["entry_reference"]), (str(self.original(entry).pk), "4/1/40"))
        approved = self.events("outgoing_approved").get()
        self.assertLess(event.created_at, approved.created_at)
        self.assertFalse(self.events("correspondence_file_uploaded").exists())

    def test_create_needs_the_permission_and_a_complete_text(self):
        for user in (self.viewer, self.auditee, self.sysadmin):
            with self.subTest(user=user.username):
                self.assertRefused(self.create, user, error=PermissionDenied)
        for field in ("addressee", "subject", "body"):
            with self.subTest(field=field):
                self.assertEqual(set(self.assertRefused(self.create, **{field: " \n "}).error_dict), {field})
        self.assertEqual(set(self.assertRefused(self.create, body="س" * (MAX_BODY_LENGTH + 1)).error_dict), {"body"})
        self.assertRefused(self.create, engagement=self.engagement)  # خارج نطاق المُعدّ

    def test_no_original_is_taken_from_a_person(self):
        entry = self.create()
        self.assertRefused(self.update, entry, uploaded=other_pdf(), body="نص آخر")
        self.assertEqual(self.fresh(entry).body, BODY)
        self.attach(entry)
        self.assertEqual({row.role for row in files.active_files(entry)}, {FileRole.ATTACHMENT})

    def test_issuer_of_start_and_cancellation_letters_stays_the_director(self):
        start = self.system_letter()
        with self.subTest("start"):
            self.assertRefused(self.update, start, self.member_auditor, issuer=Issuer.IT)
        start = self.approve(self.submitted(start))
        with self.subTest("cancellation"):
            self.assertRefused(self.update, self.cancellation(start), self.member_auditor, issuer=Issuer.IT)
        entry = self.create(self.member_auditor)
        self.update(entry, self.member_auditor, issuer=Issuer.IT, signatory=None)
        self.assertEqual((self.fresh(entry).issuer, self.fresh(entry).signatory), (Issuer.IT, self.division_head))

    def test_only_letters_without_a_problem_are_submitted(self):
        entry = self.create()
        Entry.objects.filter(pk=entry.pk).update(body="")
        self.assertIn("نص", str(self.assertRefused(self.call, "submit", entry)))
        self.assertFalse(outgoing.allowed_actions(self.preparer, self.fresh(entry))["submit"])
        Entry.objects.filter(pk=entry.pk).update(body=BODY, signatory=self.deputy)
        self.assertIn("الموقّع", str(self.assertRefused(self.call, "submit", entry)))

    def test_approves_after_upload_deadline(self):
        entry = self.create()
        with self.settings(CORRESPONDENCE_UPLOADS_UNTIL=today() - timedelta(days=1)):
            self.assertRefused(self.ready)
            for letter in (entry, self.create()):
                self.call("submit", letter)
                self.assertEqual(self.approve(letter).status, Status.APPROVED)
                self.assertEqual(files.read_verified(self.original(letter)), PDF)

    def test_referred_letter_not_cancelled_first(self):
        start = self.approve(self.submitted(self.system_letter()))
        referring = self.cancellation(start)
        can = lambda: outgoing.allowed_actions(self.director, self.fresh(start))["cancel"]  # noqa: E731
        with self.subTest("draft does not count"):
            self.assertTrue(can())
        self.approve(self.submitted(referring))
        self.assertFalse(can())
        self.assertIn("4/1/41", str(self.assertRefused(self.call, "cancel", start, "لم يخرج", actor=self.director)))
        self.call("cancel", referring, "لم يخرج", actor=self.director)
        self.assertTrue(can())
        self.assertEqual(self.call("cancel", start, "لم يخرج", actor=self.director).status, Status.CANCELLED)

    def test_issued_referring_letter_also_blocks(self):
        start = self.approve(self.submitted(self.system_letter()))
        self.sign(self.approve(self.submitted(self.cancellation(start))), self.director)
        self.assertRefused(self.call, "cancel", start, "لم يخرج", actor=self.director)

    def test_engagement_of_start_and_cancellation_letters_is_fixed(self):
        other = self.make_engagement(Division.CONTROL)
        start = self.system_letter()
        numbered = self.approve(self.submitted(start))
        for name, entry in (("start", self.system_letter(engagement=other)), ("numbered", numbered), ("cancellation", self.cancellation(numbered))):
            with self.subTest(name):
                self.assertFalse(outgoing.allowed_actions(self.director, self.fresh(entry))["link"])
                self.assertRefused(self.call, "link_engagement", entry, other.pk, actor=self.director)
                self.assertRefused(self.call, "link_engagement", entry, None, actor=self.director)
        general = self.approved()
        self.assertEqual(self.call("link_engagement", general, other.pk, actor=self.director).engagement, other)


class ModelProtectionTests(ComposedTestCase):
    def test_new_fields_freeze_with_the_number(self):
        start = self.approve(self.submitted(self.system_letter()))
        version = TemplateVersion.objects.first()
        for field, value in (("body", "آخر"), ("purpose", Purpose.CANCELLATION), ("template_version", version), ("refers_to", start)):
            for how in ("save", "update"):
                with self.subTest(field=field, how=how), self.assertRaises(ValidationError):
                    if how == "update":
                        Entry.objects.filter(pk=start.pk).update(**{field: value})
                    else:
                        entry = self.fresh(start)
                        setattr(entry, field, value)
                        entry.save()

    def test_engagement_freezes_for_start_and_cancellation_letters_only(self):
        other = self.make_engagement(Division.CONTROL)
        start = self.approve(self.submitted(self.system_letter()))
        cancellation = self.approve(self.submitted(self.cancellation(start)))
        for entry in (start, cancellation):
            for how in ("save", "update"):
                with self.subTest(kind=entry.kind, how=how), self.assertRaises(ValidationError):
                    if how == "update":
                        Entry.objects.filter(pk=entry.pk).update(engagement=other)
                    else:
                        changed = self.fresh(entry)
                        changed.engagement = other
                        changed.save()
        general = self.approved()
        Entry.objects.filter(pk=general.pk).update(engagement=other)
        general = self.fresh(general)
        general.engagement = None
        general.save()

    def assertViolates(self, name, action, *args, **kwargs):
        with self.assertRaises(IntegrityError) as caught, transaction.atomic():
            action(*args, **kwargs)
        # SQLite يسمّي عمود الفهرس الفريد لا القيد
        sqlite_unique = connection.vendor == "sqlite" and name.startswith("uniq_")
        self.assertIn("correspondence_entry.engagement_id" if sqlite_unique else name, str(caught.exception))

    def test_database_rules_for_kinds_and_purposes(self):
        start = self.system_letter()
        self.assertViolates("chk_correspondence_start_engagement", self.system_letter, engagement=None)
        purpose = {"purpose": Purpose.CANCELLATION, "refers_to": start}
        for name, fields in (
            ("another kind", {"kind": Kind.READY, **purpose}),
            ("no engagement", {"kind": Kind.GENERAL, **purpose, "engagement": None}),
            ("no reference", {"kind": Kind.GENERAL, "purpose": Purpose.CANCELLATION}),
        ):
            with self.subTest(name):
                self.assertViolates("chk_correspondence_purpose", self.system_letter, **fields)
        numbered = {"status": Status.APPROVED, "year": 2026, "number": 900, "dated_on": today().replace(year=2026), "body": ""}
        for kind in (Kind.START, Kind.GENERAL):
            with self.subTest(kind=kind):
                engagement = self.make_engagement(Division.CONTROL)
                self.assertViolates("chk_correspondence_composed_body", self.system_letter, kind=kind, engagement=engagement, **numbered)
        self.system_letter(kind=Kind.READY, **numbered)

    def test_one_active_start_and_cancellation_letter_for_an_engagement(self):
        def pairs():
            yield self.system_letter(), "uniq_correspondence_active_start", self.system_letter
            start = self.approve(self.submitted(self.system_letter(engagement=self.make_engagement(Division.CONTROL))))
            yield self.cancellation(start), "uniq_correspondence_active_cancellation", lambda: self.cancellation(start)

        for first, name, make in pairs():
            with self.subTest(name):
                self.assertViolates(name, make)
                first.is_deleted = True
                first.save()
                second = self.approve(self.submitted(make()))
                self.assertViolates(name, make)
                self.call("cancel", second, "لم يخرج", actor=self.director)
                make()


class ContentTests(ComposedTestCase):
    def test_body_change_clears_review(self):
        entry = self.pending(self.director, self.reviewer)
        self.call("review", entry, actor=self.reviewer)
        self.assertTrue(self.fresh(entry).review_fingerprint)
        self.update(entry, self.director, body="نص آخر.")
        self.assertUnreviewedDraft(entry)

    def test_fingerprint_follows_every_part_of_the_content(self):
        entry = self.fresh(self.create())
        version, other = TemplateVersion.objects.all()[:2]
        entry.template_version = version
        entry.save()
        found = [self.seen(entry)]
        for change in ({"body": "آخر"}, {"template_version": other}, {"subject": "آخر"}, {"addressee": "آخر"}):
            for field, value in change.items():
                setattr(entry, field, value)
            entry.save()
            found.append(self.seen(entry))
        self.attach(entry)
        found.append(self.seen(entry))
        self.assertEqual(len(set(found)), 6)

    def test_ready_fingerprint_unchanged_by_upgrade(self):
        """القيمة من كود 0.28.0: مراجعة صادر جاهز قائمة وقت الترقية تبقى صالحة."""
        signatory = make_user("fixed_signer", "head", id=uuid.UUID(int=28))
        entry = self.outgoing(addressee="المدير المفوض", subject="طلب بيانات", signatory=signatory)
        for role, digit in ((FileRole.ORIGINAL, "a"), (FileRole.ATTACHMENT, "c"), (FileRole.ATTACHMENT, "b")):
            EntryFile.objects.create(
                entry=entry, role=role, file="x", original_filename="x.pdf", size_bytes=1, sha256=digit * 64, uploaded_by=signatory
            )
        self.assertEqual(outgoing.content_fingerprint(entry), "c57984f3c1de1833447444646fea718cc0f6872d317237abf4e481410cae3a08")

    def test_stale_page_changes_nothing(self):
        entry = self.create()
        old = self.seen(entry)
        self.update(entry, body="كتبه غيري.")
        for name in ("submit", "update"):
            with self.subTest(name):
                action = (self.call, "submit") if name == "submit" else (self.update,)
                kwargs = {"seen_fingerprint": old} if name == "submit" else {"seen": old, "body": "ما كتبته أنا."}
                self.assertIn(STALE, str(self.assertRefused(*action, entry, **kwargs)))

    def test_unchanged_text_records_nothing(self):
        entry = self.create()
        before = AuditEvent.objects.count()
        self.update(entry, self.deputy, body=BODY.replace("\n", "\r\n"))
        self.assertEqual((AuditEvent.objects.count(), self.participants(entry)), (before, {self.preparer}))

    def test_card_number_refused_at_every_step(self):
        # قسمان لا يكتمل منهما رقم البطاقة إلا بعد التعبئة
        filled = fill("المرجع 41111111{رقم_المهمة}", {"رقم_المهمة": "11111111"})
        for field in ("addressee", "subject", "body"):
            for text in (f"بطاقة {TEST_CARD}", filled):
                with self.subTest(field=field, text=text):
                    self.assertEqual(set(self.assertRefused(self.create, **{field: text}).error_dict), {field})
                    draft = self.create()
                    self.assertEqual(set(self.assertRefused(self.update, draft, **{field: text}).error_dict), {field})
                    Entry.objects.filter(pk=draft.pk).update(**{field: text})
                    self.assertIn("رقم بطاقة", str(self.assertRefused(self.call, "submit", draft)))
                    pending = self.pending()
                    Entry.objects.filter(pk=pending.pk).update(**{field: text})
                    self.assertIn("رقم بطاقة", str(self.assertRefused(self.approve, pending)))
        self.render.assert_not_called()

    def test_text_that_prints_nothing_is_empty_at_every_step(self):
        """محارف لا تُرى تعطي ورقة فارغة برقم رسمي."""
        for field, reason in (("addressee", "اكتب الجهة"), ("subject", "اكتب موضوع الكتاب"), ("body", "اكتب نص الكتاب")):
            for text in ("\u200b", "\u2060 \u200f", "\u200b\n\u00ad"):
                with self.subTest(field=field, text=ascii(text)):
                    self.assertEqual(set(self.assertRefused(self.create, **{field: text}).error_dict), {field})
                    draft = self.create()
                    self.assertEqual(set(self.assertRefused(self.update, draft, **{field: text}).error_dict), {field})
                    Entry.objects.filter(pk=draft.pk).update(**{field: text})
                    self.assertIn(reason, self.assertRefused(self.call, "submit", draft).messages[0])
                    pending = self.pending()
                    Entry.objects.filter(pk=pending.pk).update(**{field: text})
                    self.assertIn(reason, self.assertRefused(self.approve, pending).messages[0])
        self.render.assert_not_called()
        self.assertFalse(Entry.objects.filter(number__isnull=False).exists())

    def test_unfilled_template_field_is_refused_and_named(self):
        """رمز حقل بقي في كتاب رسمي قوسٌ فارغ برقم: يُحفظ في المسودة ويُرفض تقديمه واعتماده."""
        for field in ("addressee", "subject", "body"):
            for name in ("اسم_الجهة", "عدد_كتاب_البدء"):
                with self.subTest(field=field, name=name):
                    text = f"إشارة إلى ({{{name}}})"
                    draft = self.create(**{field: text})
                    self.assertIn(f"{{{name}}}", self.assertRefused(self.call, "submit", draft).messages[0])
                    pending = self.pending()
                    Entry.objects.filter(pk=pending.pk).update(**{field: text})
                    self.assertIn(f"{{{name}}}", self.assertRefused(self.approve, pending).messages[0])
        self.render.assert_not_called()

    def test_other_braces_are_ordinary_text(self):
        body = "البند {أ} و{ رقم_المهمة } و{رقم المهمة} و{ و} و{}"
        entry = self.approve(self.pending(body=body))
        self.assertEqual(self.printed()[0].body, body)
        self.assertEqual(entry.status, Status.APPROVED)

    def test_invisible_marks_inside_text_are_kept(self):
        body = "نص\u200f فيه\u200c علامات."
        self.assertEqual(self.fresh(self.create(body=body)).body, body)

    def test_ready_letter_text_is_checked_as_before(self):
        entry = self.ready(subject="\u200b")
        self.assertEqual(self.fresh(entry).subject, "\u200b")
        self.assertEqual(self.call("submit", entry).status, Status.PENDING)


class SeparationTests(ComposedTestCase):
    def test_director_needs_review_of_own_text(self):
        entry = self.create(self.director)
        self.assertIn("reviewer", self.assertRefused(self.call, "submit", entry, actor=self.director).error_dict)
        self.call("submit", entry, actor=self.director, reviewer=self.reviewer)
        self.assertRefused(self.approve, entry)
        self.call("review", entry, actor=self.reviewer)
        self.assertEqual(self.approve(entry).status, Status.APPROVED)

    def test_deputy_cannot_approve_own_text(self):
        entry = self.pending(self.deputy)
        self.assertRefused(self.approve, entry, self.deputy)
        self.assertEqual(self.approve(entry).approved_by, self.director)

    def test_supervisor_cannot_approve_own_division_letter(self):
        entry = self.pending(self.member_auditor, issuer=Issuer.IT)
        self.assertEqual(entry.signatory, self.division_head)
        self.assertRefused(self.approve, entry, self.division_head, error=PermissionDenied)

    def test_system_draft_is_approved_by_the_director_who_started_it(self):
        entry = self.submitted(self.system_letter(created_by=self.director))
        self.assertEqual(self.approve(entry).status, Status.APPROVED)


class PreviewTests(ComposedTestCase):
    def test_preview_shows_the_saved_text_as_a_draft(self):
        entry = self.create()
        self.assertEqual(self.preview(entry), PDF)
        content, draft = self.printed()
        self.assertTrue(draft)
        self.assertEqual((content.body, content.reference, content.dated_on), (BODY, "", None))
        self.assertEqual((content.signatory_name, content.signatory_title), (self.director.full_name, outgoing.printed_title(1)))
        self.assertEqual(self.events("letter_previewed").get().object_id, str(entry.pk))
        self.call("submit", entry)
        self.assertEqual(self.preview(entry, self.director), PDF)
        self.assertFalse(EntryFile.objects.exists())

    def test_preview_without_a_signatory(self):
        self.assertEqual(self.preview(self.system_letter(signatory=None), self.director), PDF)
        self.assertEqual(self.printed()[0].signatory_name, "")

    def test_preview_refused_after_approval(self):
        entry = self.approved()
        row = self.original(entry)
        self.render.reset_mock()
        with self.subTest("intact"):
            self.assertRefused(self.preview, entry, self.director)
        with self.subTest("paper changed"), mock.patch.object(letters, "PAPER", Path("/nonexistent/paper.png")):
            self.assertRefused(self.preview, entry, self.director)
        Path(self.media, row.file.name).write_bytes(b"damaged")
        with self.subTest("damaged file"):
            self.assertRefused(self.preview, entry, self.director)
        self.render.assert_not_called()

    def test_ready_letters_have_no_preview(self):
        self.assertRefused(self.preview, self.ready(), error=Http404)


class FailureTests(ComposedTestCase):
    def test_pdf_failure_uses_no_number_and_leaves_no_file(self):
        entry = self.pending()
        self.render.side_effect = LetterPdfError("boom")
        self.assertIn("تعذر توليد", str(self.assertRefused(self.approve, entry)))
        self.render.side_effect = None
        self.assertEqual(self.approve(entry).reference, "4/1/40")

    def failing(self, event_code):
        """فشل تسجيل هذا الحدث وحده، في موضعي التسجيل معاً."""
        from apps.auditlog.service import record

        def refuse(code, *args, **kwargs):
            if code == event_code:
                raise RuntimeError("audit down")
            return record(code, *args, **kwargs)

        both = mock.patch("apps.correspondence.common.auditlog.record", side_effect=refuse)
        self.addCleanup(both.stop)
        return both, mock.patch("apps.correspondence.files.record", side_effect=refuse)

    def test_audit_failure_leaves_no_file(self):
        entry = self.pending()
        for code in ("letter_file_generated", "outgoing_approved"):
            service, stored = self.failing(code)
            with self.subTest(code), service, stored:
                self.assertRefused(self.approve, entry, error=RuntimeError)
        self.assertEqual(self.approve(entry).reference, "4/1/40")

    def test_audit_failure_stops_the_other_actions(self):
        entry = self.create()
        for code, action in (
            ("outgoing_created", self.create),
            ("outgoing_updated", lambda: self.update(entry, body="آخر")),
            ("letter_previewed", lambda: self.preview(entry)),
        ):
            service, stored = self.failing(code)
            with self.subTest(code), service, stored:
                self.assertRefused(action, error=RuntimeError)

    def test_damaged_attachment_stops_approval(self):
        entry = self.create()
        self.attach(entry)
        self.call("submit", entry)
        Path(self.media, files.active_files(entry).get().file.name).write_bytes(b"damaged")
        with self.assertRaises(ValidationError):
            self.approve(entry)
        self.assertEqual((self.fresh(entry).status, self.last_number()), (Status.PENDING, 39))
        self.assertTrue(self.events("correspondence_file_integrity_failed").exists())
        self.render.assert_not_called()


class ConfidentialityTests(ComposedTestCase):
    def test_top_secret_body_never_in_audit_detail(self):
        self.assertBodyNeverRecorded(Classification.TOP_SECRET)
        secret = [event for event in AuditEvent.objects.all() if "موضوع حساس" in json.dumps(event.detail, ensure_ascii=False)]
        self.assertEqual(secret, [])

    def test_body_is_not_recorded_at_any_level(self):
        self.assertBodyNeverRecorded(Classification.SECRET)

    def assertBodyNeverRecorded(self, classification):
        before = set(AuditEvent.objects.values_list("pk", flat=True))
        entry = self.create(classification=classification, subject="موضوع حساس", body="نص حساس أول")
        self.update(entry, body="نص حساس ثانٍ", subject="موضوع حساس آخر")
        self.preview(entry)
        self.call("submit", entry)
        self.approve(entry)
        self.call("cancel", entry, "لم يخرج", actor=self.director)
        events = AuditEvent.objects.exclude(pk__in=before)
        self.assertGreaterEqual(events.count(), 7)
        updated = events.get(event_code="outgoing_updated").detail
        self.assertEqual(updated["changed_fields"], ["body", "subject"])
        for event in events:
            with self.subTest(event.event_code):
                self.assertNotIn("نص حساس", json.dumps(event.detail, ensure_ascii=False))

    def test_out_of_scope_404(self):
        entry = self.create(self.member_auditor, engagement=self.engagement)
        for name, action in (
            ("edit", lambda: self.update(entry, self.other_head, body="آخر")),
            ("preview", lambda: self.preview(entry, self.other_head)),
            ("submit", lambda: self.call("submit", entry, actor=self.other_head)),
            ("cancel", lambda: self.call("cancel", entry, "سبب", actor=self.other_head)),
        ):
            with self.subTest(name):
                self.assertRefused(action, error=Http404)


@skipUnlessDBFeature("has_select_for_update")
class LockOrderTests(ComposedTestCase):
    def test_no_action_locks_a_row_after_its_first_event(self):
        entry = self.create(self.member_auditor, engagement=self.engagement)
        actions = {
            "create": lambda: self.create(self.member_auditor, engagement=self.engagement),
            "update": lambda: self.update(entry, self.member_auditor, body="آخر"),
            "submit": lambda: self.submitted(entry),
            "approve": lambda: self.approve(entry),
            "cancel": lambda: self.call("cancel", entry, "لم يخرج", actor=self.director),
        }
        for name, action in actions.items():
            with self.subTest(name), CaptureQueriesContext(connection) as captured:
                action()
            assert_rows_locked_before_first_event(self, captured)
            if name in ("submit", "approve", "cancel"):
                first = next(q["sql"] for q in captured.captured_queries if " FOR UPDATE" in q["sql"])
                self.assertIn('FROM "engagements_engagement"', first)


@skipUnless(connection.vendor == "postgresql", "القيود المؤجلة والأقفال في PostgreSQL وحدها")
class CommitTests(TransactionTestCase):
    def setUp(self):
        call_command("seed_roles")
        open_register()
        media = tempfile.mkdtemp(prefix="correspondence-composed-")
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        self.media = Path(media)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        patcher = mock.patch(RENDER, return_value=PDF)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.director = make_user("director", "head")
        self.deputy = make_user("deputy", "head", head_title="deputy")
        preparer = make_user("preparer", "auditor")
        self.entry = outgoing.create_general({**letter_data(), "body": BODY}, actor=preparer, ip=IP)
        self.seen = {"seen_fingerprint": outgoing.content_fingerprint(self.entry)}
        outgoing.submit(self.entry.pk, actor=preparer, ip=IP, **self.seen)

    def approve_by(self, user):
        return lambda: outgoing.approve(self.entry.pk, actor=user, ip=IP, **self.seen)

    def stored(self):
        return [path for path in self.media.rglob("*") if path.is_file()]

    def test_commit_failure_leaves_no_file(self):
        """قيد مؤجَّل لا يُكشف إلا عند COMMIT، بعد أن كُتب الملف وحُفظ صفه."""
        seen_on_disk = []

        def break_at_commit(entry, **kwargs):
            seen_on_disk.extend(self.stored())
            entry.participants.create(user_id=uuid.uuid4())

        with mock.patch("apps.correspondence.outgoing.notify_correspondence_decided", side_effect=break_at_commit):
            with self.assertRaises(IntegrityError):
                self.approve_by(self.director)()
        self.assertEqual((len(seen_on_disk), self.stored()), (1, []))
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.status, self.entry.number), (Status.PENDING, None))
        self.assertEqual((EntryFile.objects.count(), RegisterCounter.objects.get(direction=Direction.OUTGOING).last_number), (0, 0))
        self.approve_by(self.director)()
        self.assertEqual(len(self.stored()), 1)

    def test_two_approvals_of_one_letter_give_one_number_and_one_file(self):
        self.assertCountEqual(race(self.approve_by(self.director), self.approve_by(self.deputy)), ["ok", "refused"])
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.number, RegisterCounter.objects.get(direction=Direction.OUTGOING).last_number), (1, 1))
        self.assertEqual((self.entry.files.count(), len(self.stored())), (1, 1))
        self.assertEqual(AuditEvent.objects.filter(event_code__in=["outgoing_approved", "letter_file_generated"]).count(), 2)


class ComposedPageTestCase(ComposedMixin, outgoing_views.OutgoingPageTestCase):
    def text_data(self, **fields):
        data = {
            "issuer": "1", "addressee": "فروع الشركة", "subject": "طلب بيانات", "body": BODY,
            "classification": "secret", "circulation_scope": "limited_distribution", **fields,
        }
        return {name: value for name, value in data.items() if value is not None}

    def edit_data(self, entry, **fields):
        return {"body": self.fresh(entry).body, **super().edit_data(entry, **fields)}


class ComposedActionTests(ComposedMixin, outgoing_views.ActionTests):
    """أزرار المحرَّر وما يقبله الخادم، بحالات الجاهز نفسها."""

    routes = {**outgoing_views.ROUTES, "edit": "letter_edit"}
    never_offered = {"reopen", "rearchive"}
    state_count = 18

    def states(self):
        """وحالات كتاب البدء كما ينشئه النظام: على القالب الحالي، وعُدّل نصه، وعلى نسخة سابقة، ولمهمة أُلغيت؛ ثم كتاب الإلغاء."""
        yield from super().states()
        yield "start draft", self.start_draft()
        edited = self.start_draft()
        self.update(edited, self.division_head, body="نص آخر.")
        yield "edited start draft", edited
        old = self.start_draft()
        previous = TemplateVersion.objects.filter(template__key=TemplateKey.END_UNSCHEDULED).first()
        Entry.objects.filter(pk=old.pk).update(template_version=previous)
        yield "start draft on another version", old
        cancelled = self.start_draft()
        self.update(cancelled, self.division_head, body="نص آخر.")
        Engagement.objects.filter(pk=cancelled.engagement_id).update(status=EngagementStatus.CANCELLED, cancelled_reason="سبب")
        yield "start draft of a cancelled engagement", cancelled
        yield "cancellation draft", self.cancellation_draft()
        orphan = self.cancellation_draft()
        self.call("cancel", orphan.refers_to, "لم يخرج", actor=self.director)
        yield "cancellation draft of a cancelled start letter", self.fresh(orphan)
        yield "cancellation pending", self.call("submit", self.cancellation_draft(), actor=self.director)
        approved = self.approve(self.call("submit", self.cancellation_draft(), actor=self.director))
        yield "cancellation approved", approved
        yield "start letter with an approved cancellation", approved.refers_to

    def cancellation_draft(self):
        start = self.approve(self.call("submit", self.start_draft(), actor=self.director))
        Engagement.objects.filter(pk=start.engagement_id).update(status=EngagementStatus.CANCELLED, cancelled_reason="سبب")
        engagement_cancelled(start.engagement_id, actor=self.director, ip=IP)
        return Entry.objects.get(engagement=start.engagement_id, purpose=Purpose.CANCELLATION)

    def start_draft(self):
        engagement = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
        self.add_member(engagement, self.member_auditor)
        Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.IN_PROGRESS, started_at=timezone.now())
        return create_start_draft(engagement.pk, actor=self.division_head, ip=IP)

    def edit_data(self, entry, **fields):
        return {"body": self.fresh(entry).body or BODY, **super().edit_data(entry, **fields)}

    def unfit_draft(self):
        entry = self.letter()
        Entry.objects.filter(pk=entry.pk).update(body="")
        return entry


@real_pdf
class RealPdfTests(ComposedPageTestCase):
    """بالمولّد الحقيقي."""

    def setUp(self):
        super().setUp()
        self.render.side_effect = letters.render_letter_pdf

    def new_active_version(self):
        old = TemplateVersion.objects.get(template__key=TemplateKey.START_SCHEDULED, status=TemplateStatus.ACTIVE)
        who = {"actor": self.director, "ip": IP}
        draft = template_versions.start_draft(old.template_id, **who)
        seen = {"seen_fingerprint": template_versions.content_fingerprint(draft)}
        template_versions.edit_draft(draft.pk, {**template_versions.texts_of(draft), "subject": "موضوع جديد."}, **seen, **who)
        draft.refresh_from_db()
        template_versions.preview(draft.pk, **who)
        seen = {"seen_fingerprint": template_versions.content_fingerprint(draft)}
        template_versions.activate(draft.pk, **seen, actor=self.deputy, ip=IP)
        return old

    def test_approved_pdf_bytes_never_change(self):
        version = TemplateVersion.objects.get(template__key=TemplateKey.START_SCHEDULED)
        entry = self.approve(self.submitted(self.system_letter(template_version=version)))
        row = self.original(entry)
        before = files.read_verified(row)
        text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(before)).pages)
        self.assertIn("4/1/40", text)
        self.assertIn(f"{today():%Y/%m/%d}", text)
        self.new_active_version()
        version.refresh_from_db()
        self.assertEqual(version.status, TemplateStatus.ARCHIVED)
        paper = Path(self.media, "other-paper.png")
        Image.new("RGB", letters.PAPER_SIZE, "red").save(paper)
        with mock.patch.object(letters, "PAPER", paper):
            for name in ("file_preview", "file_download"):
                with self.subTest(name):
                    response = self.get(self.member_auditor, name, row.pk)
                    self.assertEqual(b"".join(response.streaming_content), before)
        self.assertEqual(self.original(entry).sha256, hashlib.sha256(before).hexdigest())

    def test_user_text_is_escaped_and_never_run_as_a_template(self):
        body = "نص <script>alert(1)</script> {{ body }} {رقم_المهمة}"
        entry = self.create(body=body)
        with mock.patch("apps.reports.pdf.html_to_pdf", side_effect=lambda html: html.encode()):
            html = re.sub("[\u200e\u200f\u2066-\u2069]", "", self.preview(entry).decode())  # بلا علامات الاتجاه
        self.assertIn("نص &lt;script&gt;alert(1)&lt;/script&gt; {{ body }} {رقم_المهمة}", html)


class PageTests(ComposedPageTestCase):
    def test_unfilled_field_is_shown_on_the_draft(self):
        entry = self.create(self.member_auditor, body="المهمة ({رقم_المهمة}).")
        for prefix, text in (("", "بقي في الكتاب الحقل {رقم_المهمة}"), ("/en", "still contains the field {رقم_المهمة}")):
            page = self.as_user(self.member_auditor).get(prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
            self.assertContains(page, text)
            self.assertFalse(page.context["can"]["submit"])

    def test_creator_who_took_part_is_among_the_participants(self):
        """مسودة النظام بلا مشاركين حتى يعدّلها أحد، ولو كان من أنشأها."""
        entry = self.system_letter(created_by=self.director)
        label = "شارك في إعداده"
        self.assertNotContains(self.page(self.director, entry), label)
        self.update(entry, self.director, body="نص آخر.")
        page = self.page(self.director, entry)
        self.assertEqual(page.context["participants"], [self.director])
        self.assertContains(page, label)

    def test_create_opens_the_draft_with_its_text(self):
        response = self.post(self.member_auditor, "letter_create", data=self.text_data(engagement=str(self.engagement.pk)), follow=True)
        entry = Entry.objects.get()
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertEqual((entry.kind, entry.body, entry.engagement, entry.signatory), (Kind.GENERAL, BODY, self.engagement, self.director))
        for text in ("نود إعلامكم بموعد الزيارة.", "نرجو تهيئة الكشوفات.", reverse("correspondence:letter_preview", args=[entry.pk])):
            self.assertContains(response, text)

    def test_create_needs_the_permission(self):
        for user in (self.viewer, self.sysadmin, self.auditee):
            with self.subTest(user=user.username):
                self.assertEqual(self.get(user, "letter_create").status_code, 403)
                self.assertEqual(self.post(user, "letter_create", data=self.text_data()).status_code, 403)

    def test_errors_name_their_field_and_keep_the_text(self):
        for fields, field in (
            ({"addressee": " "}, "addressee"),
            ({"subject": ""}, "subject"),
            ({"body": " "}, "body"),
            ({"body": f"بطاقة {TEST_CARD}"}, "body"),
            ({"signatory": str(self.signatory.pk)}, "signatory"),
        ):
            with self.subTest(field=field, fields=str(fields)):
                response = self.post(self.preparer, "letter_create", data=self.text_data(**{"addressee": "جهة مكتوبة", **fields}))
                self.assertEqual(set(response.context["form"].errors), {field})
                if field != "addressee":
                    self.assertContains(response, "جهة مكتوبة")
        self.assertFalse(Entry.objects.exists())

    def test_register_offers_both_kinds(self):
        general, ready = reverse("correspondence:letter_create"), reverse("correspondence:ready_create")
        response = self.get(self.preparer, "entry_list")
        for url in (general, ready):
            self.assertContains(response, f'href="{url}"')
        with self.settings(CORRESPONDENCE_UPLOADS_UNTIL=today() - timedelta(days=1)):
            response = self.get(self.preparer, "entry_list")
            self.assertContains(response, f'href="{general}"')
            self.assertNotContains(response, ready)
            self.assertEqual(self.get(self.preparer, "letter_create").status_code, 200)
        RolePermission.objects.filter(role=self.preparer.role, permission__code="correspondence.prepare").delete()
        self.assertNotContains(self.get(self.preparer, "entry_list"), general)

    def test_ready_editor_refuses_composed_and_reverse(self):
        composed, ready = self.create(), self.ready()
        for name, entry in (("ready_edit", composed), ("letter_edit", ready), ("letter_preview", ready)):
            with self.subTest(name):
                before = Entry.objects.filter(pk=entry.pk).values().get()
                self.assertEqual(self.get(self.preparer, name, entry.pk).status_code, 404)
                if name != "letter_preview":
                    data = self.edit_data(entry, subject="آخر", body="آخر")
                    self.assertEqual(self.post(self.preparer, name, entry.pk, data=data).status_code, 404)
                self.assertEqual(Entry.objects.filter(pk=entry.pk).values().get(), before)

    def test_edit_button_follows_the_kind(self):
        urls = {name: lambda entry, name=name: f'href="{reverse(f"correspondence:{name}", args=[entry.pk])}"' for name in ("ready_edit", "letter_edit")}
        composed, ready = self.create(), self.ready()
        for entry, own, other in ((composed, "letter_edit", "ready_edit"), (ready, "ready_edit", "letter_edit")):
            with self.subTest(own):
                html = self.page(self.preparer, entry).content.decode()
                self.assertIn(urls[own](entry), html)
                self.assertNotIn(urls[other](entry), html)

    def test_edit_saves_the_text_and_leaves_classification(self):
        entry = self.create()
        form = self.get(self.preparer, "letter_edit", entry.pk).context["form"]
        self.assertFalse({"classification", "circulation_scope", "engagement", "file", "pan_attestation"} & set(form.fields))
        self.assertEqual(form["body"].value(), BODY)
        response = self.post(self.preparer, "letter_edit", entry.pk, data=self.edit_data(entry, body="بعد التعديل."))
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertEqual(self.fresh(entry).body, "بعد التعديل.")

    def test_issuer_is_not_offered_for_a_start_letter(self):
        entry = self.system_letter()
        form = self.get(self.member_auditor, "letter_edit", entry.pk).context["form"]
        self.assertNotIn("issuer", form.fields)
        data = {**self.edit_data(entry, body="بعد التعديل."), "issuer": "6"}
        self.post(self.member_auditor, "letter_edit", entry.pk, data=data)
        self.assertEqual((self.fresh(entry).issuer, self.fresh(entry).body), (Issuer.DIRECTOR, "بعد التعديل."))

    def offered_signatories(self, form):
        """الحسابات في القائمة كما تصل إلى المتصفح."""
        return set(re.findall(r'<option value="([^"]+)"', str(form["signatory"])))

    def test_letters_about_an_engagement_offer_only_their_issuers_signatories(self):
        start = self.system_letter()
        others = {str(user.pk) for user in (self.deputy, self.division_head)}
        for entry in (start, self.cancellation(start)):
            with self.subTest(purpose=entry.purpose):
                form = self.get(self.member_auditor, "letter_edit", entry.pk).context["form"]
                self.assertEqual(self.offered_signatories(form), {str(self.director.pk)})
                data = self.edit_data(entry, body="بعد التعديل.", signatory=str(self.deputy.pk))
                response = self.post(self.member_auditor, "letter_edit", entry.pk, data=data)
                self.assertEqual(set(response.context["form"].errors), {"signatory"})
        general = self.create(self.member_auditor, engagement=self.engagement)
        for form in (
            self.get(self.member_auditor, "letter_edit", general.pk).context["form"],
            self.get(self.member_auditor, "letter_create").context["form"],
        ):
            self.assertLessEqual({str(self.director.pk), *others}, self.offered_signatories(form))

    def test_line_breaks_count_as_the_browser_counts_them(self):
        """المتصفح يعدّ السطر الجديد حرفاً ويرسله حرفين."""
        longest = "\n".join(["س" * 99] * 100)
        longest += "س" * (MAX_BODY_LENGTH - len(longest))
        entry = self.create()
        for name, args, data in (
            ("letter_create", (), self.text_data()), ("letter_edit", (entry.pk,), self.edit_data(entry)),
        ):
            with self.subTest(name):
                response = self.post(self.preparer, name, *args, data={**data, "body": (longest + "س").replace("\n", "\r\n")})
                self.assertEqual(set(response.context["form"].errors), {"body"})
                response = self.post(self.preparer, name, *args, data={**data, "body": longest.replace("\n", "\r\n")})
                self.assertEqual(response.status_code, 302)
        self.assertEqual(set(Entry.objects.values_list("body", flat=True)), {longest})

    def test_stale_edit_keeps_the_text_and_shows_the_current_one(self):
        entry = self.create()
        old = self.get(self.preparer, "letter_edit", entry.pk).context["form"]["seen_fingerprint"].value()
        self.update(entry, body="نص كتبه غيري.")
        self.attach(entry, uploaded=note("late.txt"))
        response = self.post(self.preparer, "letter_edit", entry.pk, data=self.edit_data(entry, body="ما كتبته أنا.", seen_fingerprint=old))
        for text in (STALE, "ما كتبته أنا.", "نص كتبه غيري.", "late.txt"):
            self.assertContains(response, text)
        self.assertEqual(self.fresh(entry).body, "نص كتبه غيري.")
        seen = response.context["form"]["seen_fingerprint"].value()
        self.post(self.preparer, "letter_edit", entry.pk, data=self.edit_data(entry, body="ما كتبته أنا.", seen_fingerprint=seen))
        self.assertEqual(self.fresh(entry).body, "ما كتبته أنا.")

    def test_edit_after_approval_is_refused(self):
        entry = self.pending()
        data = self.edit_data(entry, body="ما كتبته أنا.")
        self.approve(entry)
        self.assertRedirects(self.get(self.preparer, "letter_edit", entry.pk), reverse("correspondence:entry_detail", args=[entry.pk]))
        response = self.post(self.preparer, "letter_edit", entry.pk, data=data)
        self.assertContains(response, "اعتُمد هذا الكتاب وأخذ رقمه")
        self.assertEqual(self.fresh(entry).body, BODY)

    def test_out_of_scope_404(self):
        entry = self.create(self.member_auditor, engagement=self.engagement)
        for name in ("entry_detail", "letter_edit", "letter_preview"):
            with self.subTest(name):
                self.assertEqual(self.get(self.other_head, name, entry.pk).status_code, 404)
        self.assertEqual(self.post(self.other_head, "letter_edit", entry.pk, data=self.edit_data(entry)).status_code, 404)
        self.assertFalse(self.events("letter_previewed").exists())

    def test_preview_page_and_its_refusals(self):
        entry = self.create()
        response = self.get(self.preparer, "letter_preview", entry.pk)
        self.assertEqual((response["Content-Type"], b"".join(response.streaming_content)), ("application/pdf", PDF))
        self.render.side_effect = LetterPdfError("boom")
        response = self.as_user(self.preparer).get(reverse("correspondence:letter_preview", args=[entry.pk]), follow=True)
        self.assertIn("تعذر توليد", self.messages(response))
        self.render.side_effect = None
        self.call("submit", entry)
        self.approve(entry)
        response = self.as_user(self.preparer).get(reverse("correspondence:letter_preview", args=[entry.pk]), follow=True)
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertNotContains(response, reverse("correspondence:letter_preview", args=[entry.pk]))

    def test_approved_letter_is_printed_not_numbered_by_hand(self):
        """الرقم والتاريخ مطبوعان في الملف المجمّد، فلا يُطلب كتابتهما كما في الجاهز."""
        by_hand, printed = "اكتب الرقم والتاريخ على الكتاب الورقي", "اطبع ملف الكتاب، ثم ارفع نسخته بعد توقيعه."
        composed, ready = self.create(), self.ready()
        for entry, shown, hidden in ((composed, printed, by_hand), (ready, by_hand, printed)):
            with self.subTest(entry.kind):
                self.call("submit", entry)
                page = self.page(self.preparer, self.approve(entry))
                self.assertContains(page, shown)
                self.assertNotContains(page, hidden)

    def test_generated_file_is_not_called_unscanned(self):
        entry = self.create()
        self.assertNotContains(self.page(self.preparer, entry), "لا ملف في هذا القيد")
        self.call("submit", entry)
        self.approve(entry)
        self.assertNotContains(self.page(self.preparer, entry), "لم يُفحص")
        self.sign(entry)
        self.assertContains(self.page(self.preparer, entry), "لم يُفحص", count=1)
        self.assertContains(self.page(self.preparer, self.ready()), "لم يُفحص", count=1)

    def test_unprintable_characters_are_named_before_submit_and_approval(self):
        entry = self.create(body="تم \u2705 النص.", subject="موضوع \U0001f680")
        with self.subTest("preparer"):
            warning = self.page(self.preparer, entry).context["print_warning"]
            for part in ("U+2705", "U+1F680", "النص", "الموضوع"):
                self.assertIn(part, warning)
            self.assertContains(self.page(self.preparer, entry), "U+2705")
        self.call("submit", entry)
        self.assertContains(self.page(self.director, entry), "U+2705")
        self.assertNotContains(self.page(self.preparer, entry), "U+2705")
        self.assertEqual(self.approve(entry).status, Status.APPROVED)
        self.assertNotContains(self.page(self.director, entry), "U+2705")
        self.assertIsNone(self.page(self.preparer, self.create()).context["print_warning"])

    def test_failed_generation_is_a_message_not_an_error_page(self):
        entry = self.pending()
        self.render.side_effect = LetterPdfError("boom")
        seen = self.fingerprint(self.director, entry)
        response = self.post(self.director, "approve", entry.pk, data={"seen_fingerprint": seen}, follow=True)
        self.assertIn("تعذر توليد", self.messages(response))
        self.assertEqual(self.fresh(entry).status, Status.PENDING)

    def test_previews_stay_out_of_the_timeline(self):
        entry = self.create()
        self.preview(entry)
        codes = [item["event"].event_code for item in self.page(self.preparer, entry).context["timeline"]]
        self.assertEqual(codes, ["outgoing_created"])

    def test_ar_and_en_routes_with_arabic_letter_text(self):
        entry = self.create()
        for name, args, arabic, english in (
            ("letter_create", (), "كتاب عام", "General letter"),
            ("letter_edit", (entry.pk,), "تعديل نص الكتاب", "Edit letter text"),
            ("entry_detail", (entry.pk,), "معاينة PDF", "PDF preview"),
        ):
            url = reverse(f"correspondence:{name}", args=args)
            with self.subTest(name):
                self.assertContains(self.as_user(self.preparer).get(url), arabic)
                response = self.as_user(self.preparer).get(f"/en{url}")
                self.assertContains(response, english)
                self.assertContains(response, 'lang="ar"' if name == "entry_detail" else 'dir="rtl" lang="ar"')

    def test_pending_and_decided_notices_for_new_kinds(self):
        for make in (self.create, lambda **fields: self.system_letter(created_by=self.preparer, **fields)):
            entry = make(classification=Classification.TOP_SECRET, subject="موضوع حساس", addressee="جهة حساسة")
            with self.subTest(kind=entry.kind):
                self.call("submit", entry)
                self.approve(entry, self.deputy)
                rows = Notification.objects.filter(target_type="correspondence", target_id=str(entry.pk))
                self.assertEqual(
                    sorted((row.event_code, row.recipient.username) for row in rows),
                    [(Event.CORRESPONDENCE_DECIDED, "preparer")]
                    + [(Event.CORRESPONDENCE_PENDING, name) for name in ("deputy", "director")],
                )
                for user in (self.preparer, self.director):
                    self.assertNotContains(self.as_user(user).get(reverse("notifications:list")), "حساس")
