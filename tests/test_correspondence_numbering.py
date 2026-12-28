"""نماذج سجل البريد وترقيمه السنوي (docs/specs/correspondence.md §4 و§4.1 و§5.1 و§5.3)."""
from datetime import UTC, date, datetime
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.transaction import TransactionManagementError
from django.test import SimpleTestCase, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.models import Division, HeadTitle
from apps.auditlog.models import AuditEvent
from apps.correspondence.models import (
    ISSUER_DIVISION,
    CHANGEABLE_FIELDS,
    FROZEN_FIELDS,
    FROZEN_INCOMING_FIELDS,
    FROZEN_OUTGOING_FIELDS,
    NUMBERED_TRANSITIONS,
    RULED_FIELDS,
    Classification,
    Circulation,
    Direction,
    Entry,
    EntryFile,
    EntryParticipant,
    FileRole,
    FileWithdrawal,
    Issuer,
    Kind,
    RegisterCounter,
    Status,
)
from apps.correspondence.numbering import grant_number, opening_required, set_opening_number, set_opening_numbers, today
from apps.reports.models import PeriodicReport, ReportType

from tests.base import BaseUserTestCase, assert_rows_locked_before_first_event, make_user, open_register

OUT, IN = Direction.OUTGOING, Direction.INCOMING
DAY = date(2026, 12, 22)


class RegisterTestCase(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.director = make_user("director", "head")
        patcher = mock.patch("apps.correspondence.numbering.today", return_value=DAY)
        self.today = patcher.start()
        self.addCleanup(patcher.stop)

    def open(self, direction, value, actor=None):
        return set_opening_number(direction, value, actor=actor or self.director, ip="127.0.0.1")

    def outgoing(self, **fields):
        values = {
            "direction": OUT,
            "kind": Kind.READY,
            "status": Status.DRAFT,
            "issuer": Issuer.DIRECTOR,
            "addressee": "فروع الشركة",
            "subject": "موضوع",
            "created_by": self.director,
        }
        return Entry.objects.create(**{**values, **fields})

    def numbered(self, number=40, **fields):
        return self.outgoing(**{"status": Status.APPROVED, "year": 2026, "number": number, "dated_on": DAY, **fields})

    def incoming(self, **fields):
        values = {
            "direction": IN,
            "kind": Kind.INCOMING,
            "status": Status.REGISTERED,
            "year": 2026,
            "number": 18,
            "dated_on": DAY,
            "subject": "موضوع",
            "created_by": self.director,
        }
        return Entry.objects.create(**{**values, **fields})

    def stored_file(self, entry, **fields):
        values = {
            "role": FileRole.ORIGINAL,
            "file": "correspondence/x/file.pdf",
            "original_filename": "file.pdf",
            "size_bytes": 10,
            "sha256": "a" * 64,
            "uploaded_by": self.director,
        }
        return EntryFile.objects.create(entry=entry, **{**values, **fields})


class OpeningTests(RegisterTestCase):
    def test_opening_39_gives_40(self):
        self.open(OUT, 39)
        self.assertEqual(grant_number(OUT, DAY), 40)
        self.assertEqual(grant_number(OUT, DAY), 41)

    def test_opening_zero_gives_1(self):
        self.assertTrue(opening_required(OUT))
        self.open(OUT, 0)
        self.assertFalse(opening_required(OUT))
        self.assertEqual(grant_number(OUT, DAY), 1)

    def test_negative_opening_refused(self):
        with self.assertRaises(ValidationError):
            self.open(OUT, -1)
        self.assertFalse(RegisterCounter.objects.exists())

    def test_grant_without_opening_is_refused(self):
        with self.assertRaises(ValidationError):
            grant_number(OUT, DAY)
        self.assertFalse(RegisterCounter.objects.exists())

    def test_opening_correctable_until_first_grant(self):
        self.open(OUT, 39)
        first = self.assertInAuditLog("register_opening_set", username="director")
        self.assertEqual((first.detail["old_number"], first.detail["new_number"]), (None, 39))
        counter = self.open(OUT, 41)
        self.assertEqual((counter.opening_number, counter.last_number, counter.opened_by), (41, 41, self.director))
        event = AuditEvent.objects.filter(event_code="register_opening_set").order_by("created_at").last()
        self.assertEqual(
            event.detail, {"direction": "outgoing", "year": 2026, "old_number": 39, "new_number": 41}
        )
        self.assertEqual(grant_number(OUT, DAY), 42)
        with self.assertRaises(ValidationError):
            self.open(OUT, 50)
        self.assertEqual(RegisterCounter.objects.get().last_number, 42)
        self.assertEqual(AuditEvent.objects.filter(event_code="register_opening_set").count(), 2)

    def test_opening_refused_when_a_numbered_entry_exists(self):
        self.open(OUT, 39)
        self.numbered(number=39)
        with self.assertRaises(ValidationError):
            self.open(OUT, 38)

    def test_directions_are_independent(self):
        self.open(OUT, 39)
        self.assertTrue(opening_required(IN))
        with self.assertRaises(ValidationError):
            grant_number(IN, DAY)
        self.open(IN, 17)
        self.assertEqual((grant_number(IN, DAY), grant_number(OUT, DAY)), (18, 40))

    def test_opening_by_director_only(self):
        for username, extra in (
            ("deputy", {"role_code": "head", "head_title": HeadTitle.DEPUTY}),
            ("untitled", {"role_code": "head", "head_title": HeadTitle.UNSET}),
            ("supervisor", {"role_code": "supervisor"}),
        ):
            with self.subTest(username=username), self.assertRaises(PermissionDenied):
                self.open(OUT, 39, actor=make_user(username, **extra))
        self.assertFalse(RegisterCounter.objects.exists())

    def test_opening_refused_in_later_years(self):
        self.open(OUT, 39)
        self.today.return_value = date(2027, 1, 1)
        with self.assertRaises(ValidationError):
            self.open(OUT, 5)
        self.assertEqual(grant_number(OUT, date(2027, 1, 1)), 1)
        with self.assertRaises(ValidationError):
            self.open(OUT, 5)

    def test_audit_failure_keeps_the_old_opening(self):
        self.open(OUT, 39)
        with mock.patch("apps.correspondence.numbering.record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.open(OUT, 41)
        self.assertEqual(RegisterCounter.objects.get().opening_number, 39)

    def open_both(self, values):
        return set_opening_numbers(values, actor=self.director, ip="127.0.0.1")

    def test_both_directions_are_opened_together_or_not_at_all(self):
        self.open_both({IN: 17, OUT: 39})
        with transaction.atomic():
            self.assertEqual((grant_number(IN, DAY), grant_number(OUT, DAY)), (18, 40))
            transaction.set_rollback(True)
        grant_number(IN, DAY)
        events = AuditEvent.objects.count()
        with self.assertRaises(ValidationError) as caught:  # الوارد مُنح منه رقم
            self.open_both({OUT: 50, IN: 60})
        self.assertEqual(list(caught.exception.message_dict), ["incoming"])
        self.assertEqual(RegisterCounter.objects.get(direction=OUT).opening_number, 39)
        self.assertEqual(AuditEvent.objects.count(), events)

    @skipUnlessDBFeature("has_select_for_update")
    def test_both_counters_are_locked_in_fixed_order_before_the_first_event(self):
        for values in ({IN: 17, OUT: 39}, {OUT: 40, IN: 18}):
            with self.subTest(order=list(values)), CaptureQueriesContext(connection) as captured:
                self.open_both(values)
            assert_rows_locked_before_first_event(self, captured)
            locks = [query["sql"] for query in captured.captured_queries if " FOR UPDATE" in query["sql"] and "registercounter" in query["sql"]]
            self.assertEqual([OUT.value in locks[0], IN.value in locks[1], len(locks)], [True, True, 2])

    def test_open_register_helper_opens_both_directions_at_zero(self):
        open_register()
        self.assertEqual((grant_number(OUT, DAY), grant_number(IN, DAY)), (1, 1))


class YearTests(RegisterTestCase):
    def test_next_year_starts_at_1_without_opening(self):
        self.open(OUT, 39)
        self.assertEqual(grant_number(OUT, DAY), 40)
        self.assertEqual(grant_number(OUT, date(2027, 1, 1)), 1)
        self.assertEqual(grant_number(OUT, date(2027, 1, 2)), 2)
        self.assertIsNone(RegisterCounter.objects.get(year=2027).opening_number)

    def test_year_starts_at_1_even_if_previous_year_had_no_grant(self):
        self.open(OUT, 39)
        self.assertEqual(grant_number(OUT, date(2027, 1, 1)), 1)

    def test_failed_transaction_does_not_consume_number(self):
        self.open(OUT, 39)
        with self.assertRaises(RuntimeError), transaction.atomic():
            grant_number(OUT, DAY)
            raise RuntimeError
        self.assertEqual(grant_number(OUT, DAY), 40)


class OutsideTransactionTests(SimpleTestCase):
    """SimpleTestCase بلا معاملة محيطة، ويفشل إن لمست الدالة القاعدة قبل الرفض."""

    def test_grant_outside_atomic_is_refused(self):
        with self.assertRaises(TransactionManagementError):
            grant_number(OUT, DAY)

    def test_today_follows_baghdad(self):
        with mock.patch.object(timezone, "now", return_value=datetime(2026, 12, 31, 21, 30, tzinfo=UTC)):
            self.assertEqual(today(), date(2027, 1, 1))


class EntryModelTests(RegisterTestCase):
    def test_references(self):
        for entry, reference, safe_name in (
            (self.numbered(), "4/1/40", "4-1-40-2026"),
            (self.numbered(number=41, issuer=Issuer.IT), "4/6/41", "4-6-41-2026"),
            (self.incoming(), "18/2026", "18-2026"),
            (self.outgoing(), "", ""),
        ):
            with self.subTest(reference=reference):
                self.assertEqual((entry.reference, entry.safe_name), (reference, safe_name))

    def test_defaults_and_issuer_divisions(self):
        entry = self.outgoing()
        self.assertEqual(entry.classification, Classification.SECRET)
        self.assertEqual(entry.circulation_scope, Circulation.LIMITED)
        self.assertEqual([ISSUER_DIVISION[code] for code in (3, 4, 5, 6)], list(Division))
        self.assertEqual(set(ISSUER_DIVISION), {3, 4, 5, 6})

    def test_registered_without_number_or_date_refused(self):
        for missing in ({"number": None}, {"dated_on": None}, {"year": None}, {"number": None, "year": None, "dated_on": None}):
            with self.subTest(missing=list(missing)), self.assertRaises(IntegrityError), transaction.atomic():
                self.incoming(**missing)

    def test_draft_and_pending_carry_no_number(self):
        for status in (Status.DRAFT, Status.PENDING):
            self.outgoing(status=status)
            with self.subTest(status=status), self.assertRaises(IntegrityError), transaction.atomic():
                self.numbered(status=status)

    def test_status_belongs_to_direction(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.numbered(status=Status.REGISTERED)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.incoming(status=Status.APPROVED)

    def test_numbered_outgoing_requires_issuer(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.numbered(issuer=None)

    def test_number_is_unique_per_year_and_direction(self):
        self.numbered(number=18)
        self.incoming(number=18)
        self.numbered(number=18, year=2027, dated_on=date(2027, 1, 5))
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.numbered(number=18)

    def test_report_links(self):
        report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, report_number=1, created_by=self.director
        )
        self.numbered(number=1, kind=Kind.REPORT, report=report)
        # كتاب الانتهاء والكتاب العام (المرحلتان 3 و5) قيدان من غير نوع «تقرير»
        self.numbered(number=2, report=report)
        self.numbered(number=3, report=report)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.numbered(number=4, kind=Kind.REPORT, report=report)

    def test_participant_is_recorded_once(self):
        entry = self.outgoing()
        EntryParticipant.objects.create(entry=entry, user=self.director)
        with self.assertRaises(IntegrityError), transaction.atomic():
            EntryParticipant.objects.create(entry=entry, user=self.director)

    def test_participants_are_append_only(self):
        """عليهم يقوم منع من أعدّ الكتاب من اعتماده."""
        entry = self.outgoing()
        row = EntryParticipant.objects.create(entry=entry, user=self.director)
        row.user = make_user("another", "head")
        for action in (
            row.save, row.delete, entry.participants.all().delete, EntryParticipant.objects.all().delete,
            lambda: entry.participants.update(user=row.user), lambda: EntryParticipant.objects.bulk_update([row], ["user"]),
        ):
            with self.assertRaises(ValidationError), transaction.atomic():
                action()
        self.assertEqual([participant.user for participant in entry.participants.all()], [self.director])


class FrozenFieldsTests(SimpleTestCase):
    def test_every_column_is_declared_frozen_or_changeable(self):
        """عمود جديد في القيد يُفشل هذا الاختبار حتى يُقرَّر حكمه بعد الترقيم، ثم يُنقل إلى المحفِّز بهجرة."""
        columns = {field.attname for field in Entry._meta.concrete_fields}
        for direction, frozen in ((OUT, FROZEN_OUTGOING_FIELDS), (IN, FROZEN_INCOMING_FIELDS)):
            with self.subTest(direction=direction):
                declared = [*FROZEN_FIELDS, *frozen, *RULED_FIELDS, *CHANGEABLE_FIELDS[direction]]
                self.assertCountEqual(declared, columns)

    def test_transitions_name_every_numbered_status(self):
        self.assertEqual(set(NUMBERED_TRANSITIONS), set(Status) - {Status.DRAFT, Status.PENDING})


class ProtectionTests(RegisterTestCase):
    def test_queryset_cannot_bypass_the_freeze(self):
        letter, received = self.numbered(), self.incoming()
        report = self.numbered(number=41, kind=Kind.REPORT)
        for entry, values in (
            (letter, {"number": 41}),
            (letter, {"subject": "آخر"}),
            (letter, {"signatory": self.director}),
            (letter, {"created_by_id": self.director.pk}),
            (letter, {"party_name": "آخر"}),
            (letter, {"status": Status.CANCELLED}),
            (received, {"dated_on": DAY}),
            (received, {"cancelled_reason": "آخر"}),
            (report, {"engagement": None}),
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Entry.objects.filter(pk=entry.pk).update(**values)
        letter.subject = "آخر"
        with self.assertRaises(ValidationError), transaction.atomic():
            Entry.objects.bulk_update([letter], ["subject"])
        with self.assertRaises(ValidationError):
            Entry.objects.bulk_create([letter], update_conflicts=True, update_fields=["subject"], unique_fields=["id"])
        self.assertEqual(set(Entry.objects.values_list("subject", flat=True)), {"موضوع"})

    def test_queryset_still_updates_what_may_change(self):
        letter, received, draft = self.numbered(), self.incoming(), self.outgoing()
        Entry.objects.filter(pk=letter.pk).update(classification=Classification.PUBLIC, reopened_at=timezone.now())
        Entry.objects.filter(pk=received.pk).update(subject="آخر", party_name="جهة")
        Entry.objects.filter(pk=draft.pk).update(subject="آخر", status=Status.PENDING)
        self.assertEqual(Entry.objects.filter(subject="آخر").count(), 2)

    def test_files_cannot_be_upserted(self):
        stored = self.stored_file(self.outgoing())
        with self.assertRaises(ValidationError):
            EntryFile.objects.bulk_create([stored], update_conflicts=True, update_fields=["sha256"], unique_fields=["id"])
        with self.assertRaises(ValidationError), transaction.atomic():
            EntryFile.objects.bulk_update([stored], ["sha256"])

    def test_year_is_the_year_of_the_date(self):
        """للصادر سنة اعتماده وللوارد سنة تسجيله، وتاريخ القيد هو ذلك اليوم في الاتجاهين (§4.1)."""
        for make in (self.numbered, self.incoming):
            make(number=7, year=2027, dated_on=date(2027, 1, 1))
            with self.subTest(make=make.__name__), self.assertRaises(IntegrityError), transaction.atomic():
                make(number=8, year=2027, dated_on=date(2026, 12, 31))

    def test_numbered_status_moves_only_along_its_path(self):
        for status, new in (
            (Status.ISSUED, Status.CANCELLED),
            (Status.CANCELLED, Status.APPROVED),
            (Status.CANCELLED, Status.ISSUED),
        ):
            entry = self.numbered(number=50 + Entry.objects.count(), status=status)
            entry.status = new
            with self.subTest(status=status, new=new), self.assertRaises(ValidationError):
                entry.save()

    def test_models_refuse_delete(self):
        entry = self.outgoing()
        stored = self.stored_file(entry)
        withdrawal = FileWithdrawal.objects.create(file=stored, by=self.director, reason="رُفع بالخطأ")
        for target in (withdrawal, stored, entry, FileWithdrawal.objects.all(), entry.files.all(), Entry.objects.all()):
            with self.subTest(target=type(target).__name__), self.assertRaises(ValidationError):
                target.delete()
        self.assertEqual((Entry.objects.count(), EntryFile.objects.count(), FileWithdrawal.objects.count()), (1, 1, 1))

    def test_files_and_withdrawals_are_append_only(self):
        stored = self.stored_file(self.outgoing())
        withdrawal = FileWithdrawal.objects.create(file=stored, by=self.director, reason="رُفع بالخطأ")
        for row in (stored, withdrawal):
            with self.subTest(model=type(row).__name__):
                with self.assertRaises(ValidationError):
                    row.save()
                with self.assertRaises(ValidationError):
                    type(row).objects.update(pk=row.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FileWithdrawal.objects.create(file=stored, by=self.director, reason="مرة ثانية")

    def test_change_after_number_is_refused(self):
        entry = self.numbered(signatory=self.director, signatory_name="الاسم", signatory_title="المنصب")
        changes = {
            "number": 41,
            "year": 2027,
            "dated_on": date(2026, 12, 23),
            "direction": IN,
            "kind": Kind.REPORT,
            "issuer": Issuer.DEPUTY,
            "addressee": "جهة أخرى",
            "subject": "موضوع آخر",
            "signatory": make_user("other", "supervisor"),
            "signatory_name": "اسم آخر",
            "signatory_title": "منصب آخر",
            "approved_by": self.director,
            "status": Status.DRAFT,
            "is_deleted": True,
        }
        for field, value in changes.items():
            with self.subTest(field=field), self.assertRaises(ValidationError):
                fresh = Entry.objects.get(pk=entry.pk)
                setattr(fresh, field, value)
                fresh.save()
        pending = Entry.objects.get(pk=entry.pk)
        pending.status = Status.PENDING
        with self.assertRaises(ValidationError):
            pending.save(update_fields=["status"])

    def test_numbered_entry_still_moves_forward(self):
        entry = self.numbered()
        entry.status = Status.ISSUED
        entry.classification = Classification.TOP_SECRET
        entry.save()
        entry.refresh_from_db()
        self.assertEqual((entry.status, entry.classification), (Status.ISSUED, Classification.TOP_SECRET))

    def test_incoming_details_stay_editable_but_not_its_number(self):
        entry = self.incoming()
        entry.subject = "موضوع مصحَّح"
        entry.save()
        entry.number = 19
        with self.assertRaises(ValidationError):
            entry.save()
        self.assertEqual(Entry.objects.get().subject, "موضوع مصحَّح")

    def test_draft_is_editable_and_logically_deletable(self):
        entry = self.outgoing()
        entry.subject = "موضوع آخر"
        entry.save()
        entry.is_deleted = True
        entry.save(update_fields=["is_deleted", "updated_at"])
        self.assertTrue(Entry.objects.get().is_deleted)

    def test_database_refuses_deleted_numbered_entry(self):
        entry = self.numbered()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Entry.objects.filter(pk=entry.pk).update(is_deleted=True)
