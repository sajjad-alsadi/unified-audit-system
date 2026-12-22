"""ملفات سجل البريد: الحفظ والتحقق والسحب وتنظيف التخزين (docs/specs/correspondence.md §9، PRD B11)."""
import io
import shutil
import tempfile
from datetime import date, datetime, timezone as dt_timezone
from pathlib import Path
from unittest import mock, skipUnless

from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage, default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import OperationalError, connection, transaction
from django.db.transaction import TransactionManagementError
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from pypdf import PdfWriter

from apps.auditlog.models import AuditEvent
from apps.correspondence import files
from apps.correspondence.models import Classification, Direction, Entry, EntryFile, FileRole, FileWithdrawal, Kind, Status
from apps.workpapers.evidence import MAX_FILE_SIZE_BYTES
from tests.base import make_user
from tests.test_correspondence_access import AccessTestCase
from tests.test_review_rest_identity_settings import run_python

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
JPG = b"\xff\xd8\xff" + b"0" * 32
TEST_CARD = "4111 1111 1111 1111"


class Boom(Exception):
    pass


def pdf_bytes():
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def upload(name="letter.pdf", content=None, content_type="application/pdf"):
    return SimpleUploadedFile(name, pdf_bytes() if content is None else content, content_type=content_type)


def note(name="note.txt", content=b"plain note"):
    return upload(name, content, "text/plain")


class MediaTestCase(AccessTestCase):
    """تخزين ملفات مؤقت لكل اختبار."""

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp(prefix="correspondence-files-")
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)

    def stored(self):
        return {str(path.relative_to(self.media)) for path in Path(self.media).rglob("*") if path.is_file()}


class FilesTestCase(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.entry = self.incoming(classification=Classification.SECRET)

    def store_inside(self, uploaded=None, *, entry=None, role=FileRole.ATTACHMENT, pan_attestation=True, **extra):
        return files.store_file(
            entry or self.entry,
            uploaded or note(),
            role=role,
            actor=self.director,
            ip="10.0.0.5",
            pan_attestation=pan_attestation,
            **extra,
        )

    def store(self, *args, **kwargs):
        with files.discard_on_failure(), transaction.atomic():
            return self.store_inside(*args, **kwargs)

    def withdraw(self, entry_file, reason="رُفع بالخطأ"):
        with transaction.atomic():
            return files.withdraw(entry_file, reason, actor=self.director, ip="10.0.0.5")

    def assertRefused(self, *args, **kwargs):
        with self.assertRaises(ValidationError):
            self.store(*args, **kwargs)
        self.assertEqual(EntryFile.objects.count(), 0)
        self.assertEqual(self.stored(), set())
        self.assertFalse(AuditEvent.objects.filter(event_code="correspondence_file_uploaded").exists())


class StoreFileTests(FilesTestCase):
    def test_stores_row_bytes_and_event(self):
        content = pdf_bytes()
        row = self.store(upload("كتاب.PDF", content, "text/html"), role=FileRole.SIGNED, match_attested=True)
        row = EntryFile.objects.get(pk=row.pk)
        self.assertRegex(row.file.name, rf"^correspondence/{self.entry.pk}/[0-9a-f]{{32}}\.pdf$")
        self.assertEqual(self.stored(), {row.file.name})
        self.assertEqual(files.read_verified(row), content)
        self.assertEqual((row.original_filename, row.size_bytes), ("كتاب.PDF", len(content)))
        # النوع من الامتداد لا مما أرسله المتصفح
        self.assertEqual(row.content_type, "application/pdf")
        self.assertEqual((row.uploaded_by, row.match_attested), (self.director, True))
        event = AuditEvent.objects.get(event_code="correspondence_file_uploaded")
        self.assertEqual((event.object_id, event.actor, event.ip_address), (str(row.pk), self.director, "10.0.0.5"))
        self.assertEqual(event.detail["sha256"], row.sha256)
        self.assertEqual(event.detail["original_filename"], "كتاب.PDF")
        self.assertEqual(event.detail["entry_id"], str(self.entry.pk))

    def test_match_attested_is_stored_as_given(self):
        self.assertFalse(self.store(upload(), role=FileRole.SIGNED).match_attested)

    def test_rules_are_the_evidence_rules(self):
        too_big = note()
        too_big.size = MAX_FILE_SIZE_BYTES + 1
        cases = {
            "نوع ممنوع": note("page.html"),
            "حجم": too_big,
            "توقيع خاطئ": upload("fake.pdf", b"not a pdf"),
            "رقم بطاقة": note(content=f"card {TEST_CARD}".encode()),
            "رقم بطاقة في الاسم": note(f"{TEST_CARD}.txt"),
        }
        for label, uploaded in cases.items():
            with self.subTest(label):
                self.assertRefused(uploaded)
        with self.subTest("بلا إقرار"):
            self.assertRefused(pan_attestation=False)

    def test_original_must_be_pdf(self):
        for uploaded in (upload("scan.png", PNG, "image/png"), note()):
            self.assertRefused(uploaded, role=FileRole.ORIGINAL)
        self.assertEqual(self.store(upload(), role=FileRole.ORIGINAL).role, FileRole.ORIGINAL)

    def test_signed_accepts_pdf_and_images_only(self):
        self.assertRefused(note(), role=FileRole.SIGNED)
        for uploaded in (upload(), upload("a.png", PNG), upload("a.jpg", JPG), upload("a.jpeg", JPG)):
            with self.subTest(uploaded.name):
                self.store(uploaded, role=FileRole.SIGNED)

    def test_unknown_role_is_refused(self):
        with self.assertRaises(ValueError):
            self.store(role="other")
        self.assertEqual(self.stored(), set())

    def test_top_secret_events_carry_no_file_name_nor_free_text(self):
        entry = self.incoming(classification=Classification.TOP_SECRET, subject="موضوع حساس", party_name="جهة حساسة")
        row = self.store(note("اسم حساس.txt"), entry=entry)
        self.withdraw(row, "سبب حساس")
        events = AuditEvent.objects.filter(object_id=str(row.pk))
        self.assertEqual(events.count(), 2)
        for event in events:
            self.assertNotIn("حساس", str(event.detail))
            self.assertEqual(event.detail["entry_id"], str(entry.pk))

    def test_refused_outside_the_context_or_a_transaction(self):
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.store_inside()
        self.assertEqual(self.stored(), set())


class DiscardOnFailureTests(FilesTestCase):
    def test_audit_failure_leaves_no_row_and_no_file(self):
        with mock.patch("apps.correspondence.files.record", side_effect=Boom), self.assertRaises(Boom):
            self.store()
        self.assertEqual(EntryFile.objects.count(), 0)
        self.assertEqual(self.stored(), set())

    def test_row_failure_removes_the_file(self):
        with mock.patch.object(EntryFile, "save", side_effect=Boom), self.assertRaises(Boom):
            self.store()
        self.assertEqual(self.stored(), set())

    def test_partly_written_file_is_removed(self):
        def broken_save(storage, name, content, **options):
            path = Path(storage.path(name))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"half")
            raise OSError("disk full")

        with mock.patch.object(FileSystemStorage, "save", broken_save), self.assertRaises(OSError):
            self.store()
        self.assertEqual(self.stored(), set())

    def test_second_file_failure_removes_the_first(self):
        with self.assertRaises(ValidationError), files.discard_on_failure(), transaction.atomic():
            self.store_inside()
            self.assertEqual(len(self.stored()), 1)
            self.store_inside(note("page.html"))
        self.assertEqual(EntryFile.objects.count(), 0)
        self.assertEqual(self.stored(), set())

    def test_last_event_failure_removes_all(self):
        with self.assertRaises(Boom), files.discard_on_failure() as names, transaction.atomic():
            self.store_inside()
            self.store_inside()
            self.assertEqual(set(names), self.stored())
            self.assertEqual(len(names), 2)
            raise Boom
        self.assertEqual(self.stored(), set())

    def test_earlier_files_untouched(self):
        earlier = self.store()
        with self.assertRaises(Boom), files.discard_on_failure(), transaction.atomic():
            self.store_inside()
            raise Boom
        self.assertEqual(self.stored(), {earlier.file.name})
        self.assertEqual(files.read_verified(earlier), b"plain note")

    def test_process_exit_also_discards(self):
        # مهلة العامل في Gunicorn ترفع SystemExit لا Exception
        with self.assertRaises(SystemExit), files.discard_on_failure(), transaction.atomic():
            self.store_inside()
            raise SystemExit(1)
        self.assertEqual(self.stored(), set())

    def test_nested_names_reach_the_outer_context(self):
        with self.assertRaises(Boom), files.discard_on_failure() as outer, transaction.atomic():
            self.store_inside()
            with files.discard_on_failure() as inner, transaction.atomic():
                self.store_inside()
            self.assertEqual(len(inner), 1)
            self.store_inside()
            self.assertEqual(set(outer), self.stored())
            raise Boom
        self.assertEqual(self.stored(), set())

    def test_nested_failure_removes_only_its_own(self):
        with files.discard_on_failure(), transaction.atomic():
            kept = self.store_inside()
            with self.assertRaises(Boom), files.discard_on_failure(), transaction.atomic():
                self.store_inside()
                raise Boom
        self.assertEqual(self.stored(), {kept.file.name})
        self.assertEqual(EntryFile.objects.get().pk, kept.pk)

    def test_error_caught_inside_a_surviving_transaction_keeps_the_saved_file(self):
        with transaction.atomic():
            with self.assertRaises(Boom), files.discard_on_failure():
                row = self.store_inside()
                raise Boom
        self.assertEqual(files.read_verified(EntryFile.objects.get(pk=row.pk)), b"plain note")

    def test_names_kept_by_a_failed_inner_context_reach_the_outer(self):
        with self.assertRaises(Boom), files.discard_on_failure(), transaction.atomic():
            with self.assertRaises(ValueError), files.discard_on_failure():
                self.store_inside()
                raise ValueError
            self.assertEqual(len(self.stored()), 1)
            raise Boom
        self.assertEqual(self.stored(), set())

    def test_failed_deletion_is_logged_and_does_not_mask_the_error(self):
        delete = FileSystemStorage.delete
        attempts = []

        def flaky(storage, name):
            attempts.append(name)
            if len(attempts) == 1:
                raise OSError("read-only")
            delete(storage, name)

        with (
            mock.patch.object(FileSystemStorage, "delete", flaky),
            self.assertLogs("apps.correspondence.files", "ERROR") as logs,
            self.assertRaises(Boom),
            files.discard_on_failure(),
            transaction.atomic(),
        ):
            self.store_inside()
            self.store_inside()
            raise Boom
        self.assertEqual(len(attempts), 2)
        self.assertEqual(self.stored(), {attempts[0]})
        self.assertIn(attempts[0], logs.output[0])

    def test_context_is_closed_after_use(self):
        self.store()
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.store_inside()


class CommittedFilesTests(TransactionTestCase):
    """خطافات on_commit تعمل بعد COMMIT وقبل الخروج من المعاملة، فخطؤها يمر بالسياق والصف محفوظ."""

    def setUp(self):
        self.media = tempfile.mkdtemp(prefix="correspondence-commit-")
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        self.user = make_user("director", "head")
        self.entry = Entry.objects.create(
            direction=Direction.OUTGOING, kind=Kind.READY, status=Status.DRAFT, subject="موضوع", created_by=self.user
        )

    def store_inside(self):
        return files.store_file(
            self.entry, note(), role=FileRole.ATTACHMENT, actor=self.user, ip=None, pan_attestation=True
        )

    def stored(self):
        return [path for path in Path(self.media).rglob("*") if path.is_file()]

    def raise_error(self, error):
        raise error

    def test_raising_commit_hook_keeps_committed_files(self):
        for error in (Boom(), SystemExit(1)):
            for hook_first in (True, False):
                with self.subTest(error=error, hook_first=hook_first):
                    with self.assertRaises(type(error)), files.discard_on_failure(), transaction.atomic():
                        if hook_first:
                            transaction.on_commit(lambda: self.raise_error(error))
                        row = self.store_inside()
                        with files.discard_on_failure(), transaction.atomic():
                            nested = self.store_inside()
                        if not hook_first:
                            transaction.on_commit(lambda: self.raise_error(error))
                    for saved in (row, nested):
                        self.assertEqual(files.read_verified(EntryFile.objects.get(pk=saved.pk)), b"plain note")

    def test_real_rollback_removes_the_files(self):
        with self.assertRaises(Boom), files.discard_on_failure(), transaction.atomic():
            self.store_inside()
            raise Boom
        self.assertEqual(self.stored(), [])

    def test_outer_rollback_removes_files_written_only_by_the_nested_context(self):
        with self.assertRaises(Boom), files.discard_on_failure(), transaction.atomic():
            with files.discard_on_failure(), transaction.atomic():
                self.store_inside()
            raise Boom
        self.assertEqual(self.stored(), [])

    def test_unreadable_outcome_keeps_the_file(self):
        with (
            mock.patch.object(EntryFile.objects, "filter", side_effect=OperationalError),
            self.assertLogs("apps.correspondence.files", "ERROR"),
            self.assertRaises(Boom),
            files.discard_on_failure(),
            transaction.atomic(),
        ):
            self.store_inside()
            raise Boom
        self.assertEqual(len(self.stored()), 1)

    @skipUnless(connection.vendor == "postgresql", "إغلاق اتصال SQLite في الذاكرة لا أثر له")
    def test_connection_lost_at_commit_keeps_the_file(self):
        def lost():
            connection.close()
            raise OperationalError("server closed the connection")

        with (
            mock.patch.object(connection, "_commit", lost),
            self.assertLogs("apps.correspondence.files", "ERROR"),
            self.assertRaises(OperationalError),
            files.discard_on_failure(),
            transaction.atomic(),
        ):
            self.store_inside()
        self.assertEqual(len(self.stored()), 1)


class ReadAndWithdrawTests(FilesTestCase):
    def test_missing_or_altered_file_raises_file_integrity_error(self):
        row = self.store()
        path = Path(default_storage.path(row.file.name))
        path.write_bytes(b"plain n0te")
        with self.assertRaises(files.FileIntegrityError) as altered:
            files.read_verified(row)
        self.assertEqual(altered.exception.reason, "sha256_mismatch")
        path.unlink()
        with self.assertRaises(files.FileIntegrityError) as missing:
            files.read_verified(EntryFile.objects.get(pk=row.pk))
        self.assertEqual(missing.exception.reason, "file_missing")

    def test_name_outside_the_media_folder_is_an_integrity_error(self):
        for name in ("../outside.txt", ""):
            with self.subTest(name), self.assertRaises(files.FileIntegrityError) as refused:
                files.read_verified(EntryFile(entry=self.entry, file=name, sha256="0" * 64))
            self.assertEqual(refused.exception.reason, "file_unreadable")

    def test_unreadable_file_is_not_reported_as_missing(self):
        row = self.store()
        with (
            mock.patch.object(FileSystemStorage, "open", side_effect=PermissionError),
            self.assertRaises(files.FileIntegrityError) as refused,
        ):
            files.read_verified(row)
        self.assertEqual(refused.exception.reason, "file_unreadable")

    def test_withdraw_requires_reason_and_keeps_bytes(self):
        row, other = self.store(), self.store()
        for blank in ("", "  \n"):
            with self.assertRaises(ValidationError):
                self.withdraw(row, blank)
        self.assertEqual(FileWithdrawal.objects.count(), 0)
        withdrawal = self.withdraw(row, "  رُفع بالخطأ ")
        self.assertEqual((withdrawal.by, withdrawal.reason), (self.director, "رُفع بالخطأ"))
        # يخرج مما يراه الجميع، ويبقى صفه وبايتاته لشاشة المدير ومعاونه
        self.assertEqual(list(files.active_files(self.entry)), [other])
        self.assertEqual(set(self.entry.files.all()), {row, other})
        self.assertEqual(files.read_verified(row), b"plain note")
        event = AuditEvent.objects.get(event_code="correspondence_file_withdrawn")
        self.assertEqual((event.object_id, event.actor, event.ip_address), (str(row.pk), self.director, "10.0.0.5"))
        self.assertEqual((event.detail["reason"], event.detail["sha256"]), ("رُفع بالخطأ", row.sha256))

    def test_second_withdrawal_is_refused(self):
        row = self.store()
        self.withdraw(row)
        for same in (row, EntryFile.objects.get(pk=row.pk)):
            with self.assertRaises(ValidationError):
                self.withdraw(same)
        self.assertEqual(AuditEvent.objects.filter(event_code="correspondence_file_withdrawn").count(), 1)

    def test_withdraw_audit_failure_keeps_the_file_active(self):
        row = self.store()
        with mock.patch("apps.correspondence.files.record", side_effect=Boom), self.assertRaises(Boom):
            self.withdraw(row)
        self.assertEqual(list(files.active_files(self.entry)), [row])

    def test_active_files_by_role_in_one_query(self):
        signed = self.store(upload(), role=FileRole.SIGNED)
        for _index in range(3):
            self.store()
        self.assertEqual(list(files.active_files(self.entry, FileRole.SIGNED)), [signed])
        with self.assertNumQueries(1):
            for row in files.active_files(self.entry):
                str(row), str(row.uploaded_by), hasattr(row, "withdrawal")


class TransactionRequiredTests(SimpleTestCase):
    """TestCase يلفّ كل اختبار بمعاملة فلا يكشف غيابها؛ والرفض هنا يسبق أي استعلام."""

    def test_store_and_withdraw_refuse_autocommit(self):
        self.assertFalse(connection.in_atomic_block)
        with self.assertRaises(TransactionManagementError), files.discard_on_failure():
            files.store_file(None, note(), role=FileRole.ATTACHMENT, actor=None, ip=None, pan_attestation=True)
        with self.assertRaises(TransactionManagementError):
            files.withdraw(EntryFile(), "سبب", actor=None, ip=None)


class UploadsUntilTests(FilesTestCase):
    def test_uploads_stop_after_the_exception_date(self):
        with override_settings(CORRESPONDENCE_UPLOADS_UNTIL=date(2027, 6, 22)):
            # 20:59 بالتوقيت العالمي هي 23:59 ببغداد: آخر يوم مسموح
            with mock.patch("django.utils.timezone.now", return_value=datetime(2027, 6, 22, 20, 59, tzinfo=dt_timezone.utc)):
                self.assertTrue(files.uploads_open())
            with mock.patch("django.utils.timezone.now", return_value=datetime(2027, 6, 22, 21, 0, tzinfo=dt_timezone.utc)):
                self.assertFalse(files.uploads_open())
                self.assertRefused()

    @override_settings(CORRESPONDENCE_UPLOADS_UNTIL=None)
    def test_no_date_means_no_uploads(self):
        self.assertFalse(files.uploads_open())
        self.assertRefused()

    def test_closed_uploads_do_not_block_reading_or_withdrawal(self):
        row = self.store()
        with override_settings(CORRESPONDENCE_UPLOADS_UNTIL=None):
            self.assertEqual(files.read_verified(row), b"plain note")
            self.withdraw(row)


SETTING = "from django.conf import settings\nprint(settings.CORRESPONDENCE_UPLOADS_UNTIL)\n"


class UploadsUntilSettingTests(SimpleTestCase):
    def read(self, **env):
        return run_python(SETTING, **{"CORRESPONDENCE_UPLOADS_UNTIL": "", **env})

    def test_absent_closes_production_and_leaves_development_unlimited(self):
        self.assertEqual(self.read().stdout.strip(), "None")
        self.assertEqual(self.read(DEBUG="1").stdout.strip(), str(date.max))

    def test_iso_date_is_read_in_both_modes(self):
        for debug in ("0", "1"):
            result = self.read(DEBUG=debug, CORRESPONDENCE_UPLOADS_UNTIL=" 2027-06-22 ")
            self.assertEqual(result.stdout.strip(), "2027-06-22", result.stderr)

    def test_invalid_value_refuses_to_start(self):
        for debug in ("0", "1"):
            for value in ("2027/06/22", "22-06-2027", "2027-13-01", "20270622", "2027-W25-2", "never"):
                with self.subTest(debug=debug, value=value):
                    result = self.read(DEBUG=debug, CORRESPONDENCE_UPLOADS_UNTIL=value)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("CORRESPONDENCE_UPLOADS_UNTIL", result.stderr)


class VerifyMediaIntegrityTests(FilesTestCase):
    def run_command(self):
        out = io.StringIO()
        call_command("verify_media_integrity", stdout=out)
        return out.getvalue()

    def test_verify_media_integrity_covers_register_files(self):
        row = self.store()
        self.store()
        self.assertIn("correspondence=2", self.run_command())
        # المسحوب يبقى مشمولاً
        self.withdraw(row)
        self.assertIn("correspondence=2", self.run_command())
        path = Path(default_storage.path(row.file.name))
        path.write_bytes(b"altered")
        with self.assertRaisesMessage(CommandError, row.file.name):
            self.run_command()
        path.unlink()
        with self.assertRaisesMessage(CommandError, f"missing: correspondence id={row.pk}"):
            self.run_command()
