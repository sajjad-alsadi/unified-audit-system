"""دورة الصادر الجاهز: مسودة ثم مراجعة ثم اعتماد مرقّم ثم نسخة موقّعة (docs/specs/correspondence.md §5 و§9 و§10)."""
import json
import shutil
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from unittest import mock, skipUnless

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.db import connection
from django.http import Http404
from django.test import TransactionTestCase, override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.utils import translation

from apps.accounts.models import Division, User
from apps.auditlog.models import AuditEvent
from apps.correspondence import entries, files, outgoing
from apps.correspondence.access import visible_entries
from apps.correspondence.models import (
    Circulation,
    Classification,
    Direction,
    Entry,
    EntryFile,
    FileRole,
    FileWithdrawal,
    Issuer,
    Kind,
    RegisterCounter,
    Status,
)
from apps.correspondence.numbering import set_opening_number, today
from apps.reports.models import PeriodicReport, ReportType, ReportVersion
from tests.base import assert_rows_locked_before_first_event, make_user, open_register
from tests.test_correspondence_files import PNG, TEST_CARD, MediaTestCase, note, pdf_bytes, upload

IP = "10.0.0.5"
SEEN_CONTENT = ("update_draft", "submit", "review", "approve")
STALE = "تغيّر الكتاب بعد فتح الصفحة"


def other_pdf(name="letter.pdf"):
    """PDF صالح تختلف بصمته عن غيره."""
    return upload(name, pdf_bytes() + b"\n%" + uuid.uuid4().hex.encode())


def letter_data(**fields):
    return {
        "issuer": Issuer.DIRECTOR,
        "addressee": "فروع الشركة",
        "subject": "طلب بيانات",
        "signatory": None,
        "engagement": None,
        "classification": Classification.SECRET,
        "circulation_scope": Circulation.LIMITED,
        **fields,
    }


class OutgoingTestCase(MediaTestCase):
    def setUp(self):
        super().setUp()
        set_opening_number(Direction.OUTGOING, 39, actor=self.director, ip=IP)

    def create(self, actor=None, uploaded=None, *, pan_attestation=True, **fields):
        return outgoing.create_ready(
            letter_data(**fields),
            other_pdf() if uploaded is None else uploaded,
            actor=actor or self.preparer,
            ip=IP,
            pan_attestation=pan_attestation,
        )

    def call(self, name, target, *args, actor=None, **kwargs):
        # مستخدم جديد من القاعدة كما في كل طلب، فلا تبقى صلاحية مخبأة
        actor = User.objects.get(pk=(actor or self.preparer).pk)
        if name in SEEN_CONTENT and "seen_fingerprint" not in kwargs:
            kwargs["seen_fingerprint"] = self.seen(target)  # صفحة فُتحت الآن
        module = entries if hasattr(entries, name) else outgoing
        return getattr(module, name)(target.pk, *args, actor=actor, ip=IP, **kwargs)

    def seen(self, entry):
        return outgoing.content_fingerprint(self.fresh(entry))

    def update(self, entry, actor=None, uploaded=None, seen=None, **fields):
        seen = self.seen(entry) if seen is None else seen
        return self.call(
            "update_draft", entry, fields, actor=actor, upload=uploaded, pan_attestation=True, seen_fingerprint=seen
        )

    def attach(self, entry, actor=None, uploaded=None):
        return self.call("add_attachment", entry, uploaded or note(), actor=actor, pan_attestation=True)

    def sign(self, entry, actor=None, uploaded=None, match_attested=True, **kwargs):
        return self.call(
            "attach_signed",
            entry,
            uploaded or other_pdf("signed.pdf"),
            actor=actor,
            pan_attestation=True,
            match_attested=match_attested,
            **kwargs,
        )

    def pending(self, actor=None, reviewer=None, **fields):
        entry = self.create(actor, **fields)
        return self.call("submit", entry, actor=actor, reviewer=reviewer)

    def approve(self, entry, actor=None):
        return self.call("approve", entry, actor=actor or self.director)

    def approved(self, **kwargs):
        return self.approve(self.pending(**kwargs))

    def issued(self, **kwargs):
        entry = self.approved(**kwargs)
        self.sign(entry)
        return self.fresh(entry)

    def reviewed(self, reviewer=None):
        """كتاب كتبه المدير وراجعه غيره."""
        entry = self.pending(self.director, reviewer or self.deputy)
        return self.call("review", entry, actor=reviewer or self.deputy)

    def fresh(self, entry):
        return Entry.objects.get(pk=entry.pk)

    def participants(self, entry):
        return {row.user for row in entry.participants.select_related("user")}

    def original(self, entry):
        return files.active_files(entry, FileRole.ORIGINAL).get()

    def events(self, code):
        return AuditEvent.objects.filter(event_code=code)

    def last_number(self):
        return RegisterCounter.objects.get(direction=Direction.OUTGOING).last_number

    def assertRefused(self, action, *args, error=ValidationError, **kwargs):
        """الرفض لا يترك أثراً: لا صف ولا ملف ولا رقم ولا حدث."""
        def state():
            return (
                list(Entry.objects.order_by("pk").values()),
                EntryFile.objects.count(),
                FileWithdrawal.objects.count(),
                self.last_number(),
                self.stored(),
                AuditEvent.objects.count(),
            )

        before = state()
        with self.assertRaises(error) as caught:
            action(*args, **kwargs)
        self.assertEqual(state(), before)
        return caught.exception

    def assertUnreviewedDraft(self, entry):
        entry = self.fresh(entry)
        self.assertEqual(entry.status, Status.DRAFT)
        self.assertEqual(
            (entry.reviewed_by, entry.reviewed_at, entry.review_fingerprint, entry.review_requested_from), (None, None, "", None)
        )

    def report_entry(self, status=Status.APPROVED, **fields):
        report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, report_number=next(self.numbers), created_by=self.director
        )
        number = {} if status == Status.PENDING else {"year": today().year, "number": 900, "dated_on": today()}
        return self.outgoing(kind=Kind.REPORT, status=status, report=report, addressee="جهة", **number, **fields)

    def version(self, report, number, is_watermarked=False):
        return ReportVersion.objects.create(
            report=report,
            version_no=number,
            file=ContentFile(b"%PDF-1.4 " + str(number).encode(), name="v.pdf"),
            is_watermarked=is_watermarked,
            created_by=self.director,
        )


class DraftTests(OutgoingTestCase):
    def test_create_keeps_file_participant_and_event_without_number(self):
        entry = self.fresh(self.create(engagement=self.engagement, actor=self.member_auditor))
        self.assertEqual((entry.direction, entry.kind, entry.status), (Direction.OUTGOING, Kind.READY, Status.DRAFT))
        self.assertEqual((entry.number, entry.signatory, entry.engagement), (None, self.director, self.engagement))
        self.assertEqual(self.participants(entry), {self.member_auditor})
        self.assertEqual(self.original(entry).uploaded_by, self.member_auditor)
        self.assertEqual(self.events("outgoing_created").get().object_id, str(entry.pk))
        self.assertEqual(self.last_number(), 39)

    def test_prepare_permission_is_required(self):
        for user in (self.viewer, self.sysadmin, self.auditee, make_user("root_viewer", "viewer", is_superuser=True)):
            with self.subTest(user=user.username):
                self.assertRefused(self.create, user, error=PermissionDenied)

    def test_original_is_one_clean_pdf(self):
        self.assertRefused(self.create, uploaded=False)
        self.assertRefused(self.create, uploaded=upload("scan.png", PNG, "image/png"))
        self.assertRefused(self.create, pan_attestation=False)

    def test_fields_are_validated_by_name(self):
        for field, value in (
            ("addressee", "  "),
            ("subject", ""),
            ("subject", "س" * 501),
            ("addressee", f"نص {TEST_CARD}"),
            ("subject", f"نص {TEST_CARD}"),
            ("issuer", 9),
            ("issuer", None),
            ("classification", "x"),
            ("signatory", self.deputy),
            ("engagement", self.make_engagement(Division.FINANCIAL_AUDIT)),
        ):
            with self.subTest(field=field, value=str(value)[:20]):
                self.assertEqual(list(self.assertRefused(self.create, **{field: value}).message_dict), [field])

    def test_edit_records_changes_and_participant_only_when_something_changed(self):
        entry = self.create()
        self.update(entry, self.deputy, subject=" طلب بيانات ")
        self.assertEqual(self.participants(entry), {self.preparer})
        self.assertFalse(self.events("outgoing_updated").exists())
        self.update(entry, self.deputy, subject="موضوع آخر")
        self.assertEqual(self.participants(entry), {self.preparer, self.deputy})
        self.assertEqual(self.events("outgoing_updated").get().detail["changes"], {"subject": ["طلب بيانات", "موضوع آخر"]})

    def test_edit_never_touches_number_state_or_classification(self):
        entry = self.create()
        self.update(entry, subject="آخر", status=Status.APPROVED, number=5, classification=Classification.PUBLIC, created_by=self.deputy)
        entry = self.fresh(entry)
        self.assertEqual((entry.status, entry.number, entry.classification), (Status.DRAFT, None, Classification.SECRET))
        self.assertEqual(entry.created_by, self.preparer)

    def test_replacing_original_withdraws_previous_and_keeps_its_bytes(self):
        entry = self.create()
        first = self.original(entry)
        self.update(entry, self.deputy, uploaded=other_pdf("v2.pdf"))
        self.assertEqual(self.original(entry).original_filename, "v2.pdf")
        withdrawal = FileWithdrawal.objects.get()
        self.assertEqual((withdrawal.file, withdrawal.by), (first, self.deputy))
        self.assertTrue(withdrawal.reason)
        self.assertTrue(files.read_verified(first))
        self.assertIn(self.deputy, self.participants(entry))

    def test_refused_replacement_keeps_the_original(self):
        entry = self.create()
        self.assertRefused(self.update, entry, uploaded=upload("scan.png", PNG, "image/png"))
        self.assertEqual(files.active_files(entry).count(), 1)

    def test_draft_delete_is_logical(self):
        entry = self.create()
        self.call("delete_draft", entry)
        self.assertTrue(Entry.objects.get(pk=entry.pk).is_deleted)
        self.assertEqual(len(self.stored()), 1)
        self.assertFalse(visible_entries(self.director).filter(pk=entry.pk).exists())
        self.assertTrue(self.events("outgoing_draft_deleted").exists())
        with self.assertRaises(Http404):
            self.update(entry, subject="بعد الحذف")

    def test_draft_deleted_by_preparer_or_head_only(self):
        entry = self.create(self.member_auditor, engagement=self.engagement)
        self.assertRefused(self.call, "delete_draft", entry, actor=self.division_head, error=PermissionDenied)
        self.call("delete_draft", entry, actor=self.deputy)

    def test_approved_cannot_be_deleted(self):
        self.assertRefused(self.call, "delete_draft", self.pending())
        self.assertRefused(self.call, "delete_draft", self.approved(), actor=self.director)


class SubmitTests(OutgoingTestCase):
    def test_submit(self):
        entry = self.fresh(self.pending())
        self.assertEqual((entry.status, entry.submitted_by), (Status.PENDING, self.preparer))
        self.assertIsNotNone(entry.submitted_at)
        self.assertIsNone(entry.number)
        self.assertTrue(self.events("outgoing_submitted").exists())
        self.assertRefused(self.call, "submit", entry)

    def test_submit_without_available_signatory_is_refused(self):
        entry = self.create(issuer=Issuer.IT)
        self.assertEqual(entry.signatory, self.division_head)
        User.objects.filter(pk=self.division_head.pk).update(is_active=False)
        self.assertRefused(self.call, "submit", entry)
        self.update(entry, subject="آخر", signatory=None)
        self.assertIsNone(self.fresh(entry).signatory)
        self.assertRefused(self.call, "submit", entry)

    def test_preparer_chooses_between_two_signatories(self):
        second = make_user("director2", "head")
        entry = self.create()
        self.assertIsNone(entry.signatory)
        self.assertRefused(self.call, "submit", entry)
        self.update(entry, signatory=second)
        self.assertEqual(self.call("submit", entry).signatory, second)

    def test_division_letter_signatory_is_division_supervisor(self):
        expected = {
            Issuer.DIRECTOR: {self.director},
            Issuer.DEPUTY: {self.deputy},
            Issuer.FINANCIAL: {self.other_head},
            Issuer.CONTROL: {self.signatory},
            Issuer.SETTLEMENTS: {self.reviewer},
            Issuer.IT: {self.division_head},
        }
        for issuer, users in expected.items():
            with self.subTest(issuer=issuer):
                self.assertEqual(set(outgoing.signatories(issuer)), users)
        for flags in ({"is_active": False}, {"is_deleted": True}, {"division": Division.CONTROL}):
            with self.subTest(**flags):
                User.objects.filter(pk=self.division_head.pk).update(
                    **{"is_active": True, "is_deleted": False, "division": Division.IT_PAYMENT_SYSTEMS, **flags}
                )
                self.assertFalse(outgoing.signatories(Issuer.IT).exists())
        self.assertFalse(outgoing.signatories(9).exists())

    def test_reviewer_is_required_only_when_director_participated(self):
        entry = self.create(self.director)
        self.assertRefused(self.call, "submit", entry, actor=self.director)
        self.call("submit", entry, actor=self.director, reviewer=self.reviewer)
        self.assertEqual(self.fresh(entry).review_requested_from, self.reviewer)
        self.assertTrue(visible_entries(self.reviewer).filter(pk=entry.pk).exists())
        # لا يُمنح أحد رؤية الكتاب بمراجعة لا يحتاجها
        self.assertRefused(self.call, "submit", self.create(), reviewer=self.reviewer)

    def test_reviewer_must_be_deputy_or_supervisor(self):
        entry = self.create(self.director)
        self.update(entry, self.division_head_as_member(entry), subject="آخر")
        for reviewer in (
            make_user("director2", "head"),
            make_user("untitled", "head", head_title=""),
            make_user("inactive_deputy", "head", head_title="deputy", is_active=False),
            self.preparer,
            self.viewer,
            self.director,
            self.division_head,  # شارك في الإعداد
        ):
            with self.subTest(reviewer=reviewer.username):
                self.assertRefused(self.call, "submit", entry, actor=self.director, reviewer=reviewer)
        self.assertEqual(set(outgoing.eligible_reviewers(entry)), {self.deputy, self.other_head, self.reviewer, self.signatory})

    def division_head_as_member(self, entry):
        Entry.objects.filter(pk=entry.pk).update(engagement=self.engagement)
        return self.division_head

    def test_submit_needs_an_original(self):
        entry = self.create()
        self.call("withdraw_file", self.original(entry), "ملف خاطئ")
        self.assertRefused(self.call, "submit", entry)
        self.update(entry, uploaded=other_pdf())
        self.assertEqual(self.call("submit", entry).status, Status.PENDING)


class ApprovalTests(OutgoingTestCase):
    def assertCannotApprove(self, entry, user):
        problem = outgoing.approval_problem(self.fresh(entry), user)
        self.assertTrue(problem)
        self.assertEqual(self.assertRefused(self.approve, entry, user).messages, [problem])

    def assertApproves(self, entry, user):
        self.assertIsNone(outgoing.approval_problem(self.fresh(entry), user))
        self.assertEqual(self.approve(entry, user).status, Status.APPROVED)

    def test_approval_table(self):
        # كتبها أو عدّلها غير المدير: يعتمدها المدير مباشرة
        self.assertApproves(self.pending(), self.director)
        by_deputy = self.pending(self.deputy)
        self.assertCannotApprove(by_deputy, self.deputy)
        self.assertApproves(by_deputy, self.director)
        # كتبها المدير: يراجعها غيره ثم يعتمدها هو
        for reviewer in (self.deputy, self.reviewer):
            mine = self.pending(self.director, reviewer)
            self.assertCannotApprove(mine, self.director)
            self.assertIn("يراجعه غيرك", outgoing.approval_problem(mine, self.director))
            self.call("review", mine, actor=reviewer)
            self.assertApproves(mine, self.director)
        # المعاون يعتمد ما لم يكتبه ولم يعدّله، ولو كتبه المدير
        self.assertApproves(self.pending(), self.deputy)
        self.assertApproves(self.pending(self.director, self.reviewer), self.deputy)

    def test_edit_by_director_requires_review_and_by_deputy_blocks_him_even_when_reviewed(self):
        entry = self.create()
        self.update(entry, self.director, subject="عدّله المدير")
        self.update(entry, self.deputy, addressee="عدّله المعاون")
        self.call("submit", entry, reviewer=self.reviewer)
        self.assertCannotApprove(entry, self.director)
        self.call("review", entry, actor=self.reviewer)
        self.assertCannotApprove(entry, self.deputy)
        self.assertApproves(entry, self.director)

    def test_unset_title_does_not_approve(self):
        entry = self.pending()
        self.assertCannotApprove(entry, make_user("untitled", "head", head_title=""))

    def test_division_supervisor_does_not_approve_his_division_letter(self):
        entry = self.pending(issuer=Issuer.IT, actor=self.member_auditor)
        for user in (self.division_head, self.member_auditor):
            self.assertRefused(self.approve, entry, user, error=PermissionDenied)
            self.assertTrue(outgoing.approval_problem(entry, user))
        self.assertApproves(entry, self.director)

    def test_only_pending_is_approved(self):
        for entry in (self.create(), self.approved()):
            self.assertCannotApprove(entry, self.director)

    def test_approve_grants_number_and_today(self):
        with translation.override("en"):
            entry = self.fresh(self.approved())
        self.assertEqual((entry.reference, entry.year, entry.dated_on), ("4/1/40", today().year, today()))
        self.assertEqual((entry.signatory_name, entry.signatory_title), ("director", "مدير القسم"))
        self.assertEqual((entry.approved_by, entry.status), (self.director, Status.APPROVED))
        self.assertIsNotNone(entry.approved_at)
        event = self.events("outgoing_approved").get()
        self.assertEqual((event.actor, event.detail["entry_reference"]), (self.director, "4/1/40"))
        User.objects.filter(pk=self.director.pk).update(full_name="اسم آخر")
        self.assertEqual(self.fresh(entry).signatory_name, "director")

    def test_printed_titles_of_deputy_and_division(self):
        self.assertEqual(self.approved(issuer=Issuer.DEPUTY).signatory_title, "معاون المدير")
        division = self.approved(issuer=Issuer.CONTROL)
        self.assertEqual((division.reference, division.signatory_title), ("4/4/41", "مسؤول شعبة الرقابة"))

    def test_number_year_and_date_come_from_one_day(self):
        entry = self.pending()
        with mock.patch.object(outgoing, "today", return_value=today()) as fixed:
            self.approve(entry)
        fixed.assert_called_once()

    def test_nothing_is_approved_before_opening_number(self):
        entry = self.pending()
        RegisterCounter.objects.update(opening_number=None)
        self.assertRefused(self.approve, entry)

    def test_signatory_deactivated_or_retitled_blocks_approval_without_number(self):
        make_user("director2", "head")  # وجود موقّع آخر لا يجيز المختار
        entry = self.pending(signatory=self.director)
        for flags in ({"is_active": False}, {"head_title": "deputy"}, {"is_deleted": True}):
            with self.subTest(**flags):
                User.objects.filter(pk=self.director.pk).update(**flags)
                self.assertCannotApprove(entry, self.deputy)
                User.objects.filter(pk=self.director.pk).update(is_active=True, is_deleted=False, head_title="director")
        letter = self.pending(issuer=Issuer.IT)
        User.objects.filter(pk=self.division_head.pk).update(division=Division.CONTROL)
        self.assertCannotApprove(letter, self.deputy)

    def test_approver_account_is_read_fresh(self):
        entry = self.pending()
        self.assertTrue(self.deputy.has_permission("correspondence.approve"))
        for flags in ({"is_active": False}, {"head_title": ""}, {"role": self.preparer.role}):
            with self.subTest(**{key: str(value) for key, value in flags.items()}):
                User.objects.filter(pk=self.deputy.pk).update(**flags)
                self.assertRefused(outgoing.approve, entry.pk, actor=self.deputy, ip=IP, seen_fingerprint=self.seen(entry))
                User.objects.filter(pk=self.deputy.pk).update(is_active=True, head_title="deputy", role=self.director.role)

    def test_altered_file_blocks_approval(self):
        entry = self.create()
        attachment = self.attach(entry)
        self.call("submit", entry)
        for row in (self.original(entry), attachment):
            with self.subTest(role=row.role):
                path = Path(default_storage.path(row.file.name))
                content = path.read_bytes()
                path.write_bytes(content + b"x")
                self.assertDamagedIsRefusedAndLogged(entry, row, "sha256_mismatch")
                path.unlink()
                self.assertDamagedIsRefusedAndLogged(entry, row, "file_missing")
                path.write_bytes(content)
        self.assertApproves(entry, self.director)

    def assertDamagedIsRefusedAndLogged(self, entry, row, reason):
        before = self.events("correspondence_file_integrity_failed").count()
        with self.assertRaises(ValidationError):
            self.approve(entry)
        self.assertEqual((self.fresh(entry).status, self.last_number()), (Status.PENDING, 39))
        events = self.events("correspondence_file_integrity_failed")
        self.assertEqual(events.count(), before + 1)
        event = events.latest("created_at")
        self.assertEqual((event.object_id, event.detail["reason"]), (str(row.pk), reason))

    def test_withdrawn_damaged_file_does_not_block(self):
        entry = self.create()
        attachment = self.attach(entry)
        self.call("withdraw_file", attachment, "خاطئ")
        Path(default_storage.path(attachment.file.name)).unlink()
        self.call("submit", entry)
        self.assertApproves(entry, self.director)

    def test_audit_failure_rolls_back_number_and_status(self):
        entry = self.pending()
        with mock.patch.object(outgoing, "record", side_effect=RuntimeError("audit")):
            self.assertRefused(self.approve, entry, error=RuntimeError)
            self.assertRefused(self.create, error=RuntimeError)


class ReviewTests(OutgoingTestCase):
    def test_review_is_recorded_with_fingerprint(self):
        entry = self.fresh(self.reviewed())
        self.assertEqual((entry.reviewed_by, entry.status), (self.deputy, Status.PENDING))
        self.assertEqual(entry.review_fingerprint, outgoing.content_fingerprint(entry))
        self.assertTrue(self.events("outgoing_reviewed").exists())
        self.assertRefused(self.call, "review", entry, actor=self.reviewer, error=Http404)
        self.assertRefused(self.call, "review", entry, actor=self.deputy)

    def test_eligibility_is_checked_again_at_review(self):
        entry = self.pending(self.director, self.deputy)
        for title in ("", "director"):
            with self.subTest(title=title):
                User.objects.filter(pk=self.deputy.pk).update(head_title=title)
                self.assertRefused(self.call, "review", entry, actor=self.deputy)
        self.assertRefused(self.call, "review", entry, actor=self.director)

    def test_auditor_has_no_review_and_draft_is_not_reviewed(self):
        entry = self.pending(self.director, self.deputy, engagement=self.engagement)
        self.assertRefused(self.call, "review", entry, actor=self.member_auditor, error=PermissionDenied)
        self.assertRefused(self.call, "review", self.create(), actor=self.deputy)

    def test_change_after_review_invalidates(self):
        second = make_user("director2", "head")
        changes = {
            "addressee": lambda entry: self.update(entry, addressee="جهة أخرى"),
            "subject": lambda entry: self.update(entry, subject="موضوع آخر"),
            "issuer": lambda entry: self.update(entry, issuer=Issuer.DEPUTY, signatory=None),
            "signatory": lambda entry: self.update(entry, signatory=second),
            "attachment": lambda entry: self.attach(entry),
            "file": lambda entry: self.update(entry, uploaded=other_pdf()),
        }
        for name, change in changes.items():
            with self.subTest(name):
                entry = self.pending(self.director, self.deputy, signatory=self.director)
                Entry.objects.filter(pk=entry.pk).update(created_by=self.preparer)  # ليراه المعدِّل
                self.call("review", entry, actor=self.deputy)
                before = outgoing.content_fingerprint(self.fresh(entry))
                change(entry)
                self.assertUnreviewedDraft(entry)
                self.assertNotEqual(outgoing.content_fingerprint(self.fresh(entry)), before)
                self.assertEqual(self.participants(entry), {self.director, self.preparer})
                self.assertTrue(self.events("outgoing_updated").latest("created_at").detail["returned_to_draft"])

    def test_content_changed_behind_the_service_is_refused_by_fingerprint(self):
        entry = self.reviewed()
        Entry.objects.filter(pk=entry.pk).update(subject="تغيّر خارج الخدمة")
        self.assertRefused(self.approve, entry)

    def test_mismatched_review_blocks_an_approver_who_did_not_participate(self):
        entry = self.reviewed(self.reviewer)
        Entry.objects.filter(pk=entry.pk).update(subject="تغيّر خارج الخدمة")
        refusal = self.assertRefused(self.approve, entry, self.deputy)
        self.assertIn("بعد مراجعته", refusal.messages[0])

    def test_unchanged_save_keeps_the_review(self):
        entry = self.reviewed()
        self.update(entry, self.director, subject=entry.subject)
        self.assertEqual(self.fresh(entry).reviewed_by, self.deputy)

    def test_swapping_original_and_attachment_changes_fingerprint(self):
        first, second = pdf_bytes() + b"\n%1", pdf_bytes() + b"\n%2"
        prints = []
        for original, attachment in ((first, second), (second, first)):
            entry = self.create(uploaded=upload("a.pdf", original))
            self.attach(entry, uploaded=upload("b.pdf", attachment))
            prints.append(outgoing.content_fingerprint(entry))
        self.assertNotEqual(*prints)

    def test_fingerprint_ignores_attachment_order_and_signed_copy(self):
        one, two = note("1.txt", b"one"), note("2.txt", b"two")
        original = pdf_bytes()
        prints = []
        for order in ((one, two), (two, one)):
            entry = self.create(uploaded=upload("a.pdf", original))
            for uploaded in order:
                uploaded.seek(0)
                self.attach(entry, uploaded=uploaded)
            prints.append(outgoing.content_fingerprint(entry))
        self.assertEqual(*prints)
        self.call("submit", entry)
        self.approve(entry)
        self.sign(entry)
        self.assertEqual(outgoing.content_fingerprint(self.fresh(entry)), prints[0])

    def test_withdrawing_attachment_invalidates_review(self):
        entry = self.create(self.director)
        row = self.attach(entry, self.director)
        self.call("submit", entry, actor=self.director, reviewer=self.reviewer)
        self.call("review", entry, actor=self.reviewer)
        self.call("withdraw_file", row, "مرفق خاطئ", actor=self.deputy)
        self.assertUnreviewedDraft(entry)
        self.assertEqual(self.participants(entry), {self.director, self.deputy})

    def test_participants_survive_return_and_edit(self):
        entry = self.reviewed()
        self.call("return_to_draft", entry, "صحّح المخاطَب", actor=self.deputy)
        self.assertUnreviewedDraft(entry)
        self.assertEqual(self.fresh(entry).return_reason, "صحّح المخاطَب")
        self.update(entry, self.deputy, addressee="جهة أخرى")
        self.assertEqual(self.participants(entry), {self.director, self.deputy})
        # المعاون صار مشاركاً فلا يراجع
        self.assertRefused(self.call, "submit", entry, actor=self.director, reviewer=self.deputy)
        self.call("submit", entry, actor=self.director, reviewer=self.reviewer)
        self.assertEqual(self.fresh(entry).return_reason, "")

    def test_return_by_head_or_requested_reviewer_with_reason(self):
        entry = self.pending(self.director, self.reviewer, engagement=self.engagement)
        self.assertRefused(self.call, "return_to_draft", entry, " ", actor=self.reviewer)
        self.assertRefused(self.call, "return_to_draft", entry, TEST_CARD, actor=self.reviewer)
        self.assertRefused(self.call, "return_to_draft", entry, "سبب", actor=self.member_auditor, error=PermissionDenied)
        self.call("return_to_draft", entry, "سبب", actor=self.reviewer)
        self.assertEqual(self.events("outgoing_returned").get().detail["reason"], "سبب")
        self.assertRefused(self.call, "return_to_draft", entry, "سبب", actor=self.deputy)
        self.call("return_to_draft", self.pending(), "سبب", actor=self.director)

    def test_supervisor_who_participated_does_not_return(self):
        entry = self.create(self.member_auditor, engagement=self.engagement)
        self.update(entry, self.division_head, subject="عدّله المسؤول")
        self.call("submit", entry, actor=self.member_auditor)
        self.assertRefused(self.call, "return_to_draft", entry, "سبب", actor=self.division_head, error=PermissionDenied)


class SeenContentTests(OutgoingTestCase):
    """المراجعة والاعتماد والتقديم والتعديل لما رآه المستخدم في صفحته، لا لما صار إليه الكتاب بعدها."""

    def rewrite(self, entry, reviewer):
        """يعيده المدير ويغيّره ويقدّمه ثانية، وصفحة غيره ما زالت مفتوحة."""
        self.call("return_to_draft", entry, "تعديل", actor=self.director)
        self.update(entry, self.director, subject="النسخة الثانية")
        self.call("submit", entry, actor=self.director, reviewer=reviewer)

    def assertStale(self, name, entry, *args, **kwargs):
        for seen in (kwargs.pop("seen"), "", None):
            with self.subTest(seen=seen):
                refusal = self.assertRefused(self.call, name, entry, *args, seen_fingerprint=seen, **kwargs)
                self.assertIn(STALE, refusal.messages[0])

    def test_review_from_an_old_page_does_not_stamp_the_new_version(self):
        entry = self.pending(self.director, self.deputy)
        old = self.seen(entry)
        self.rewrite(entry, self.deputy)
        self.assertStale("review", entry, actor=self.deputy, seen=old)
        self.assertTrue(outgoing.approval_problem(self.fresh(entry), self.director))
        self.call("review", entry, actor=self.deputy)
        self.approve(entry)

    def test_approval_from_an_old_page_does_not_number_the_new_version(self):
        entry = self.pending(self.director, self.reviewer)
        old = self.seen(entry)
        self.rewrite(entry, self.reviewer)
        self.assertStale("approve", entry, actor=self.deputy, seen=old)
        self.assertEqual(self.approve(entry, self.deputy).subject, "النسخة الثانية")

    def test_replaced_file_is_a_new_version_too(self):
        entry = self.create()
        old = self.seen(entry)
        self.update(entry, uploaded=other_pdf())
        self.call("submit", entry)
        self.assertStale("approve", entry, actor=self.director, seen=old)

    def test_submit_from_an_old_page_is_refused(self):
        entry = self.create()
        old = self.seen(entry)
        self.update(entry, self.deputy, addressee="جهة أخرى")
        self.assertStale("submit", entry, seen=old)

    def test_stale_form_does_not_overwrite_a_colleague(self):
        entry = self.create()
        old = self.seen(entry)
        self.update(entry, self.deputy, addressee="جهة أخرى")
        self.assertStale("update_draft", entry, {"addressee": "فروع الشركة", "subject": "آخر"}, seen=old)
        self.assertEqual(self.fresh(entry).addressee, "جهة أخرى")

    def test_argument_is_required(self):
        entry = self.pending()
        for name, args in (("approve", ()), ("review", ()), ("submit", ()), ("update_draft", ({},))):
            with self.subTest(name), self.assertRaises(TypeError):
                getattr(outgoing, name)(entry.pk, *args, actor=self.director, ip=IP)


class ClassificationTests(OutgoingTestCase):
    def reclassify(self, entry, classification, actor=None, scope=Circulation.LIMITED):
        return self.call("reclassify", entry, classification, scope, actor=actor)

    def cancelled(self):
        return self.call("cancel", self.approved(), "لم يخرج", actor=self.director)

    def test_preparer_raises_in_every_status_without_touching_state(self):
        for make in (self.create, self.pending, self.approved, self.issued, self.cancelled):
            entry = self.fresh(make())
            with self.subTest(status=entry.status):
                self.reclassify(entry, Classification.TOP_SECRET)
                raised = self.fresh(entry)
                self.assertEqual((raised.classification, raised.status), (Classification.TOP_SECRET, entry.status))
                self.assertRefused(self.reclassify, entry, Classification.SECRET, error=PermissionDenied)
                self.reclassify(entry, Classification.SECRET, self.deputy)

    def test_review_survives_classification_change(self):
        entry = self.reviewed()
        self.reclassify(entry, Classification.TOP_SECRET, self.director)
        self.assertEqual(self.fresh(entry).reviewed_by, self.deputy)
        self.approve(entry)

    def test_participant_raises_but_a_mere_viewer_does_not(self):
        entry = self.create(self.member_auditor, engagement=self.engagement)
        self.assertRefused(self.reclassify, entry, Classification.TOP_SECRET, self.division_head, error=PermissionDenied)
        self.update(entry, self.division_head, subject="آخر")
        self.reclassify(entry, Classification.TOP_SECRET, self.division_head)

    def test_raising_hides_it_from_the_team(self):
        entry = self.create(self.preparer)
        self.call("link_engagement", entry, self.engagement.pk, actor=self.director)
        self.assertTrue(visible_entries(self.member_auditor).filter(pk=entry.pk).exists())
        self.reclassify(entry, Classification.TOP_SECRET)
        self.assertRefused(self.reclassify, entry, Classification.PUBLIC, self.member_auditor, error=Http404)

    def test_report_entry_is_classified(self):
        self.reclassify(self.report_entry(), Classification.TOP_SECRET, self.director)


class LinkTests(OutgoingTestCase):
    def link(self, entry, engagement, actor=None):
        return self.call("link_engagement", entry, engagement and engagement.pk, actor=actor)

    def setUp(self):
        super().setUp()
        self.second = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)

    def test_preparer_without_refer_links_before_approval_only(self):
        for make in (self.create, self.pending):
            entry = make(self.member_auditor)
            with self.subTest(status=entry.status):
                linked = self.link(entry, self.engagement, self.member_auditor)
                self.assertEqual((linked.engagement, linked.status), (self.engagement, entry.status))
                for target in (self.second, None):
                    self.assertRefused(self.link, entry, target, self.division_head, error=PermissionDenied)
                self.assertEqual(self.link(entry, self.second, self.deputy).engagement, self.second)
                self.assertIsNone(self.link(entry, None, self.director).engagement)

    def test_refer_holder_links_what_he_sees_and_a_mere_auditor_does_not(self):
        entry = self.create(self.member_auditor)
        self.link(entry, self.second, self.division_head)  # مسؤول الشعبة يرى ما أعدّه أعضاؤها ولم يشارك
        colleague = self.create(self.reviewer)
        Entry.objects.filter(pk=colleague.pk).update(signatory=None, review_requested_from=self.other_auditor)
        self.add_member(self.engagement, self.other_auditor)
        self.assertRefused(self.link, colleague, self.engagement, self.other_auditor, error=PermissionDenied)

    def test_approved_letter_is_linked_by_head_only(self):
        entry = self.approved(actor=self.member_auditor)
        for user in (self.member_auditor, self.division_head):
            self.assertRefused(self.link, entry, self.engagement, user, error=PermissionDenied)
        self.assertEqual(self.link(entry, self.engagement, self.deputy).reference, entry.reference)

    def test_both_ends_must_be_visible(self):
        outside = self.make_engagement(Division.FINANCIAL_AUDIT)
        self.assertRefused(self.link, self.create(self.member_auditor), outside, self.member_auditor)
        self.assertRefused(self.link, self.create(self.director), self.engagement, self.member_auditor, error=Http404)

    def test_review_survives_linking(self):
        entry = self.reviewed()
        self.link(entry, self.engagement, self.director)
        self.assertEqual(self.fresh(entry).reviewed_by, self.deputy)

    def test_report_engagement_is_not_changed_here(self):
        entry = self.report_entry()
        for target in (self.engagement, None):
            self.assertRefused(self.link, entry, target, self.director)


class NumberedLetterTests(OutgoingTestCase):
    def test_stale_edit_after_approval_is_refused(self):
        entry = self.approved()
        for refusal in (
            self.assertRefused(self.update, entry, subject="صفحة قديمة"),
            self.assertRefused(self.update, entry, uploaded=other_pdf()),
            self.assertRefused(self.attach, entry),
        ):
            self.assertIn("اعتُمد هذا الكتاب وأخذ رقمه", refusal.messages[0])
        self.assertRefused(self.call, "return_to_draft", entry, "سبب", actor=self.director)
        self.assertEqual((self.fresh(entry).status, self.fresh(entry).reference), (Status.APPROVED, "4/1/40"))

    def test_signed_copy_issues_and_requires_attestation(self):
        entry = self.approved()
        self.assertTrue(outgoing.awaiting_signed_copy(entry))
        for attested in (False, None, "yes"):
            with self.subTest(attested=attested):
                self.assertRefused(self.sign, entry, match_attested=attested)
        self.assertRefused(self.call, "attach_signed", entry, other_pdf(), pan_attestation=False, match_attested=True)
        row = self.sign(entry, uploaded=upload("scan.png", PNG, "image/png"))
        entry = self.fresh(entry)
        self.assertEqual((row.role, row.match_attested, entry.status), (FileRole.SIGNED, True, Status.ISSUED))
        self.assertFalse(outgoing.awaiting_signed_copy(entry))
        self.assertTrue(self.events("outgoing_issued").exists())

    def test_newer_signed_copy_keeps_previous(self):
        entry = self.issued()
        self.sign(entry, self.deputy)
        self.assertEqual(files.active_files(entry, FileRole.SIGNED).count(), 2)
        self.assertEqual(self.events("outgoing_issued").count(), 1)

    def test_signed_copy_by_preparer_or_head_only(self):
        entry = self.pending(self.member_auditor, engagement=self.engagement)
        self.assertRefused(self.sign, entry, self.member_auditor)
        self.approve(entry)
        self.assertRefused(self.sign, entry, self.division_head, error=PermissionDenied)
        self.assertRefused(self.sign, entry, self.member_auditor, report_version_id=uuid.uuid4())
        self.sign(entry, self.member_auditor)

    def test_original_of_approved_and_last_signed_of_issued_cannot_be_withdrawn(self):
        entry = self.create()
        attachment = self.attach(entry)
        self.call("submit", entry)
        self.approve(entry)
        for row in (self.original(entry), attachment):
            refusal = self.assertRefused(self.call, "withdraw_file", row, "سبب", actor=self.director)
            self.assertIn("اعتُمد هذا الكتاب وأخذ رقمه", refusal.messages[0])
        first = self.sign(entry)
        self.assertRefused(self.call, "withdraw_file", first, "سبب", actor=self.director)
        second = self.sign(entry)
        self.assertRefused(self.call, "withdraw_file", first, "")
        self.call("withdraw_file", first, "نسخة غير واضحة")
        self.assertRefused(self.call, "withdraw_file", second, "سبب")
        self.assertEqual(self.fresh(entry).status, Status.ISSUED)

    def test_original_of_pending_returns_letter_to_draft_and_blocks_submit(self):
        entry = self.reviewed()
        self.call("withdraw_file", self.original(entry), "ملف خاطئ", actor=self.director)
        self.assertUnreviewedDraft(entry)
        self.assertEqual(self.events("outgoing_updated").get().detail["changed_fields"], ["original"])
        refusal = self.assertRefused(self.call, "submit", entry, actor=self.director, reviewer=self.deputy)
        self.assertIn("لا ملف أصل", refusal.messages[0])

    def test_withdraw_by_uploader_or_head_and_once(self):
        entry = self.create(self.member_auditor, engagement=self.engagement)
        row = self.attach(entry, self.member_auditor)
        self.assertRefused(self.call, "withdraw_file", row, "سبب", actor=self.division_head, error=PermissionDenied)
        self.call("withdraw_file", row, "سبب", actor=self.member_auditor)
        self.assertRefused(self.call, "withdraw_file", row, "سبب", actor=self.member_auditor, error=Http404)
        self.assertRefused(self.call, "withdraw_file", row, "سبب", actor=self.director)

    def test_cancel_keeps_number_requires_reason(self):
        entry = self.approved()
        self.assertRefused(self.call, "cancel", entry, "  ", actor=self.director)
        self.assertRefused(self.call, "cancel", entry, "سبب", error=PermissionDenied)
        untitled = make_user("untitled", "head", head_title="")
        self.assertIn("غير محددة", self.assertRefused(self.call, "cancel", entry, "سبب", actor=untitled).messages[0])
        cancelled = self.fresh(self.call("cancel", entry, "لم يخرج", actor=self.deputy))
        self.assertEqual((cancelled.status, cancelled.reference), (Status.CANCELLED, "4/1/40"))
        self.assertEqual((cancelled.cancelled_by, cancelled.cancelled_reason), (self.deputy, "لم يخرج"))
        self.assertIsNotNone(cancelled.cancelled_at)
        self.assertEqual(self.events("outgoing_cancelled").get().detail["reason"], "لم يخرج")
        self.assertFalse(outgoing.awaiting_signed_copy(cancelled))

    def test_cancelled_number_is_never_granted_again(self):
        self.call("cancel", self.approved(), "لم يخرج", actor=self.director)
        self.assertEqual(self.approved().reference, "4/1/41")

    def test_issued_and_report_entries_cannot_be_cancelled(self):
        self.assertRefused(self.call, "cancel", self.issued(), "سبب", actor=self.director)
        self.assertRefused(self.call, "cancel", self.pending(), "سبب", actor=self.director)
        self.assertRefused(self.call, "cancel", self.report_entry(), "سبب", actor=self.director, error=Http404)

    def test_signed_upload_on_cancelled_is_refused(self):
        entry = self.approved()
        self.call("cancel", entry, "لم يخرج", actor=self.director)
        self.assertRefused(self.sign, entry)


class ScopeTests(OutgoingTestCase):
    def actions(self, entry, row):
        return {
            "update_draft": (entry, {"subject": "آخر"}),
            "delete_draft": (entry,),
            "submit": (entry,),
            "review": (entry,),
            "return_to_draft": (entry, "سبب"),
            "approve": (entry,),
            "cancel": (entry, "سبب"),
            "withdraw_file": (row, "سبب"),
        }

    def assertAll404(self, entry, row, actor):
        for name, (target, *args) in self.actions(entry, row).items():
            with self.subTest(name):
                self.assertRefused(self.call, name, target, *args, actor=actor, error=Http404)
        with self.subTest("add_attachment"):
            self.assertRefused(self.attach, entry, actor, error=Http404)

    def test_out_of_scope_letter_is_404_for_every_action(self):
        entry = self.create()
        self.assertAll404(entry, self.original(entry), self.other_auditor)
        self.assertRefused(self.sign, entry, self.other_auditor, error=Http404)

    def test_incoming_and_report_entries_are_not_handled_here(self):
        for entry in (self.incoming(), self.report_entry(Status.PENDING)):
            row = EntryFile.objects.create(
                entry=entry, role=FileRole.ATTACHMENT, file="x", original_filename="x", size_bytes=1, sha256="0", uploaded_by=self.director
            )
            with self.subTest(kind=entry.kind):
                self.assertAll404(entry, row, self.director)
                self.assertTrue(outgoing.approval_problem(entry, self.director))
        self.assertRefused(self.sign, self.incoming(), self.director, error=Http404)

    def test_permission_without_eligible_role_does_nothing(self):
        root = make_user("root_viewer", "viewer", is_superuser=True)
        self.assertRefused(self.approve, self.pending(), root, error=Http404)


class ReportSignedCopyTests(OutgoingTestCase):
    def setUp(self):
        super().setUp()
        self.entry = self.report_entry()
        self.v1 = self.version(self.entry.report, 1)

    def test_version_is_required_and_belongs_to_the_report(self):
        other = self.version(self.report_entry_of_another(), 1)
        draft = self.version(self.entry.report, 9, is_watermarked=True)
        for value in (None, "", "not-a-uuid", uuid.uuid4(), other.pk, draft.pk):
            with self.subTest(value=str(value)):
                self.assertRefused(self.sign, self.entry, self.director, report_version_id=value)

    def report_entry_of_another(self):
        return PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2025, report_number=1, created_by=self.director
        )

    def test_waiting_ends_only_with_the_latest_version(self):
        v2 = self.version(self.entry.report, 2)
        row = self.sign(self.entry, self.director, report_version_id=str(self.v1.pk))
        entry = self.fresh(self.entry)
        self.assertEqual((row.report_version, entry.status), (self.v1, Status.ISSUED))
        self.assertTrue(outgoing.awaiting_signed_copy(entry))
        self.sign(entry, self.director, report_version_id=v2.pk)
        self.assertFalse(outgoing.awaiting_signed_copy(entry))
        self.version(entry.report, 3, is_watermarked=True)
        self.assertFalse(outgoing.awaiting_signed_copy(entry))
        self.version(entry.report, 4)
        self.assertTrue(outgoing.awaiting_signed_copy(entry))


class AwaitingTests(OutgoingTestCase):
    def test_unnumbered_and_incoming_do_not_wait(self):
        for entry in (self.create(), self.pending(), self.incoming()):
            self.assertFalse(outgoing.awaiting_signed_copy(entry))


class TopSecretAuditTests(OutgoingTestCase):
    def test_events_reveal_no_subject_addressee_reason_or_file_name(self):
        before = set(AuditEvent.objects.values_list("pk", flat=True))
        entry = self.create(
            self.director,
            other_pdf("ملف حساس.pdf"),
            classification=Classification.TOP_SECRET,
            subject="موضوع حساس",
            addressee="جهة حساسة",
        )
        self.update(entry, self.director, uploaded=other_pdf("ملف حساس 2.pdf"), subject="موضوع حساس ثانٍ", addressee="جهة حساسة ثانية")
        row = self.attach(entry, self.director, note("مرفق حساس.txt"))
        self.call("withdraw_file", row, "سبب حساس", actor=self.director)
        for _round in range(2):
            self.call("submit", entry, actor=self.director, reviewer=self.reviewer)
            self.call("review", entry, actor=self.reviewer)
            if not _round:
                self.call("return_to_draft", entry, "سبب حساس", actor=self.reviewer)
        self.approve(entry)
        self.call("cancel", entry, "سبب حساس", actor=self.director)
        events = AuditEvent.objects.exclude(pk__in=before)
        self.assertGreaterEqual(events.count(), 14)
        for event in events:
            with self.subTest(event=event.event_code):
                self.assertNotIn("حساس", json.dumps(event.detail, ensure_ascii=False))


@skipUnlessDBFeature("has_select_for_update")
class LockOrderTests(OutgoingTestCase):
    def test_no_action_locks_a_row_after_its_first_event(self):
        entry = self.create(self.director, engagement=self.engagement)
        self.attach(entry, self.director)
        row = files.active_files(entry, FileRole.ATTACHMENT).get()
        by = {"actor": self.director}
        actions = {
            "create": lambda: self.create(self.director, engagement=self.engagement),
            "update": lambda: self.update(entry, self.director, uploaded=other_pdf(), subject="آخر"),
            "attach": lambda: self.attach(entry, self.director),
            "withdraw": lambda: self.call("withdraw_file", row, "سبب", **by),
            "submit": lambda: self.call("submit", entry, reviewer=self.reviewer, **by),
            "return": lambda: self.call("return_to_draft", entry, "سبب", **by),
            "resubmit": lambda: self.call("submit", entry, reviewer=self.reviewer, **by),
            "review": lambda: self.call("review", entry, actor=self.reviewer),
            "reclassify": lambda: self.call("reclassify", entry, Classification.PUBLIC, Circulation.PUBLIC, **by),
            "link": lambda: self.call("link_engagement", entry, self.make_engagement(Division.CONTROL).pk, **by),
            "approve": lambda: self.approve(entry),
            "sign": lambda: self.sign(entry, self.director),
        }
        for name, action in actions.items():
            with self.subTest(name), CaptureQueriesContext(connection) as captured:
                action()
            assert_rows_locked_before_first_event(self, captured)
            if name == "approve":
                locks = [q["sql"] for q in captured.captured_queries if " FOR UPDATE" in q["sql"]]
                tables = [next(t for t in ("engagements_engagement", "correspondence_registercounter", "correspondence_entry") if f'FROM "{t}"' in sql) for sql in locks]
                self.assertEqual(tables, ["engagements_engagement", "correspondence_entry", "correspondence_registercounter"])


@skipUnless(connection.vendor == "postgresql", "يتطلب قفل الصفوف في PostgreSQL")
class ConcurrencyTests(TransactionTestCase):
    def setUp(self):
        call_command("seed_roles")
        open_register()
        media = tempfile.mkdtemp(prefix="correspondence-race-")
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.director = make_user("director", "head")
        self.deputy = make_user("deputy", "head", head_title="deputy")
        self.preparer = make_user("preparer", "auditor")
        self.entry = outgoing.create_ready(
            letter_data(), other_pdf(), actor=self.preparer, ip=IP, pan_attestation=True
        )
        self.seen = {"seen_fingerprint": outgoing.content_fingerprint(self.entry)}
        outgoing.submit(self.entry.pk, actor=self.preparer, ip=IP, **self.seen)

    def race(self, *actions):
        ready = Barrier(len(actions))

        def run(action):
            try:
                ready.wait(timeout=10)
                action()
                return "ok"
            except ValidationError:
                return "refused"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            return list(pool.map(run, actions))

    def approve_by(self, user):
        return lambda: outgoing.approve(self.entry.pk, actor=user, ip=IP, **self.seen)

    def test_two_approvals_of_one_letter_give_one_number(self):
        self.assertCountEqual(self.race(self.approve_by(self.director), self.approve_by(self.deputy)), ["ok", "refused"])
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.number, RegisterCounter.objects.get(direction=Direction.OUTGOING).last_number), (1, 1))
        self.assertEqual(AuditEvent.objects.filter(event_code="outgoing_approved").count(), 1)

    def test_edit_racing_approval_never_changes_an_approved_letter(self):
        def edit():
            outgoing.update_draft(self.entry.pk, {"subject": "موضوع آخر"}, actor=self.preparer, ip=IP, **self.seen)

        results = self.race(self.approve_by(self.director), edit)
        self.assertCountEqual(results, ["ok", "refused"])
        self.entry.refresh_from_db()
        expected = (Status.APPROVED, "طلب بيانات", 1) if results[0] == "ok" else (Status.DRAFT, "موضوع آخر", None)
        self.assertEqual((self.entry.status, self.entry.subject, self.entry.number), expected)
