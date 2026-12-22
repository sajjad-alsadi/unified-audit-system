"""تسجيل الوارد وتعديله وإغلاقه وملفاته (docs/specs/correspondence.md §8.1 و§8.2 و§9 و§10)."""
import json
from datetime import timedelta
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.db import connection
from django.test import override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.utils import translation

from apps.accounts.models import Division
from apps.auditlog.models import AuditEvent
from apps.correspondence import incoming
from apps.correspondence.access import visible_entries
from apps.correspondence.models import (
    Circulation,
    Classification,
    Direction,
    Entry,
    EntryFile,
    FileRole,
    FileWithdrawal,
    PartyType,
    ReceivedVia,
    RegisterCounter,
    Status,
)
from apps.correspondence.numbering import set_opening_number, today
from apps.engagements.models import Engagement
from tests.base import assert_rows_locked_before_first_event, make_user
from tests.test_correspondence_files import PNG, TEST_CARD, MediaTestCase, note, upload

IP = "10.0.0.5"
SECRET_WORDS = ("موضوع حساس", "جهة حساسة", "ملف حساس", "سبب حساس", "ملاحظة حساسة")


class IncomingTestCase(MediaTestCase):
    def setUp(self):
        super().setUp()
        set_opening_number(Direction.INCOMING, 17, actor=self.director, ip=IP)
        self.registrar = self.other_auditor

    def data(self, **fields):
        return {
            "party_type": PartyType.EXTERNAL,
            "party_entity": None,
            "party_name": "جهة خارجية",
            "party_unit": "",
            "their_number": "",
            "their_date": None,
            "received_on": today(),
            "received_via": ReceivedVia.PAPER,
            "subject": "طلب بيانات",
            "notes": "",
            "no_file_reason": "",
            "engagement": None,
            "classification": Classification.SECRET,
            "circulation_scope": Circulation.LIMITED,
            **fields,
        }

    def register(self, uploads=None, *, actor=None, pan_attestation=True, **fields):
        return incoming.register_incoming(
            self.data(**fields),
            [upload()] if uploads is None else uploads,
            actor=actor or self.registrar,
            ip=IP,
            pan_attestation=pan_attestation,
        )

    def call(self, name, target, *args, actor=None, **kwargs):
        return getattr(incoming, name)(target.pk, *args, actor=actor or self.registrar, ip=IP, **kwargs)

    def close(self, entry, reason="للحفظ والعلم", actor=None):
        return self.call("close_incoming", entry, reason, actor=actor or self.director)

    def events(self, code):
        return AuditEvent.objects.filter(event_code=code)

    def assertRefusedRegister(self, field=None, **kwargs):
        before = (Entry.objects.count(), self.last_number(), self.stored(), AuditEvent.objects.count())
        with self.assertRaises(ValidationError) as caught:
            self.register(**kwargs)
        self.assertEqual((Entry.objects.count(), self.last_number(), self.stored(), AuditEvent.objects.count()), before)
        if field:
            self.assertEqual(list(caught.exception.message_dict), [field])
        return caught.exception

    def last_number(self):
        return RegisterCounter.objects.get(direction=Direction.INCOMING).last_number


class RegisterTests(IncomingTestCase):
    def test_register_gives_number_and_event(self):
        entry = self.register([upload("letter.pdf"), upload("scan.png", PNG, "image/png")])
        entry = Entry.objects.get(pk=entry.pk)
        self.assertEqual(entry.reference, f"18/{today().year}")
        self.assertEqual((entry.status, entry.created_by, entry.dated_on), (Status.REGISTERED, self.registrar, today()))
        self.assertEqual(
            {row.original_filename: row.role for row in entry.files.all()},
            {"letter.pdf": FileRole.ORIGINAL, "scan.png": FileRole.ATTACHMENT},
        )
        event = self.events("incoming_registered").get()
        self.assertEqual((event.actor, event.ip_address, event.object_id), (self.registrar, IP, str(entry.pk)))
        self.assertEqual(event.detail["entry_reference"], entry.reference)
        self.assertEqual(self.events("correspondence_file_uploaded").count(), 2)

    def test_number_year_and_date_come_from_one_day(self):
        with mock.patch.object(incoming, "today", return_value=today()) as fixed:
            self.register()
        fixed.assert_called_once()

    def test_register_permission_is_required(self):
        for user in (self.viewer, self.sysadmin, self.auditee):
            with self.subTest(user=user.username), self.assertRaises(PermissionDenied):
                self.register(actor=user)
        self.assertEqual(self.last_number(), 17)

    def test_nothing_is_registered_before_opening_number(self):
        RegisterCounter.objects.all().delete()
        with self.assertRaises(ValidationError):
            self.register()
        self.assertEqual((Entry.objects.count(), self.stored()), (0, set()))

    def test_file_or_reason_is_required(self):
        self.assertRefusedRegister("no_file_reason", uploads=[])
        self.assertRefusedRegister("no_file_reason", uploads=[], no_file_reason="   ")
        entry = self.register([], no_file_reason="رُفض الملف والأصل في خزانة القسم", pan_attestation=False)
        self.assertEqual(entry.no_file_reason, "رُفض الملف والأصل في خزانة القسم")

    def test_refused_file_registers_nothing_and_names_the_file(self):
        error = self.assertRefusedRegister("files", uploads=[upload("good.pdf"), upload("bad.exe", b"MZ")])
        self.assertIn("bad.exe", " ".join(error.messages))
        self.assertRefusedRegister("files", uploads=[upload()], pan_attestation=False)

    def test_future_received_date_refused(self):
        self.assertRefusedRegister("received_on", received_on=today() + timedelta(days=1))
        self.assertRefusedRegister("received_on", received_on=None)
        self.assertEqual(self.register(received_on=today() - timedelta(days=400)).year, today().year)

    def test_party_rules(self):
        self.assertRefusedRegister("party_entity", party_type=PartyType.INTERNAL, party_entity=None)
        self.assertRefusedRegister("party_name", party_type=PartyType.EXTERNAL, party_name="  ")
        self.assertRefusedRegister("party_type", party_type="")
        self.assertRefusedRegister("party_type", party_type="other")

        internal = self.register(party_type=PartyType.INTERNAL, party_entity=self.entity, party_name="نص زائد")
        self.assertEqual((internal.party_entity, internal.party_name), (self.entity, "جهة"))
        external = self.register(party_entity=self.entity)
        self.assertEqual((external.party_entity, external.party_name), (None, "جهة خارجية"))
        with translation.override("en"):  # الاسم المحفوظ عربي مهما كانت لغة المُسجِّل
            shrine = self.register(party_type=PartyType.SHRINE, party_name="", party_unit="قسم")
            bank = self.register(party_type=PartyType.CENTRAL_BANK, party_name="نص زائد")
        self.assertEqual((shrine.party_name, shrine.party_unit), ("العتبة العباسية المقدسة", "قسم"))
        self.assertEqual((bank.party_name, bank.party_entity), ("البنك المركزي العراقي", None))

    def test_deleted_or_inactive_entity_is_refused(self):
        for flags in ({"is_deleted": True}, {"is_active": False}):
            with self.subTest(**flags):
                type(self.entity).objects.filter(pk=self.entity.pk).update(is_deleted=False, is_active=True)
                type(self.entity).objects.filter(pk=self.entity.pk).update(**flags)
                self.assertRefusedRegister("party_entity", party_type=PartyType.INTERNAL, party_entity=self.entity)

    def test_text_with_card_number_is_refused(self):
        for field in ("subject", "party_name", "party_unit", "their_number", "notes", "no_file_reason"):
            with self.subTest(field=field):
                self.assertRefusedRegister(field, **{field: f"نص {TEST_CARD}"})

    def test_too_long_text_and_unknown_choices_are_validation_errors(self):
        self.assertRefusedRegister("subject", subject="س" * 501)
        self.assertRefusedRegister("subject", subject="")
        self.assertRefusedRegister("classification", classification="unknown")
        self.assertRefusedRegister("received_via", received_via="")

    def test_link_only_to_engagement_in_scope(self):
        outside = self.make_engagement(Division.FINANCIAL_AUDIT)
        self.assertRefusedRegister("engagement", engagement=outside)
        self.assertRefusedRegister("engagement", engagement=self.engagement, actor=self.other_auditor)
        entry = self.register(engagement=self.engagement, actor=self.member_auditor)
        self.assertEqual(entry.engagement, self.engagement)
        self.assertRefusedRegister("engagement", engagement=outside, actor=self.member_auditor)

    def test_audit_failure_rolls_back_number_and_files(self):
        with mock.patch.object(incoming, "record", side_effect=RuntimeError("audit")), self.assertRaises(RuntimeError):
            self.register()
        self.assertEqual((Entry.objects.count(), EntryFile.objects.count(), self.stored()), (0, 0, set()))
        self.assertEqual(self.last_number(), 17)

    @override_settings(CORRESPONDENCE_UPLOADS_UNTIL=None)
    def test_registering_without_file_works_while_uploads_are_stopped(self):
        self.assertRefusedRegister("files")
        self.assertEqual(self.register([], no_file_reason="الرفع متوقف").number, 18)


class EditTests(IncomingTestCase):
    def update(self, entry, actor=None, **fields):
        return self.call("update_incoming", entry, self.data(**fields), actor=actor)

    def test_edit_by_registrar_until_closed_then_by_head_only(self):
        entry = self.register()
        self.assertEqual(self.update(entry, subject="موضوع مصحح").subject, "موضوع مصحح")
        with self.assertRaises(PermissionDenied):
            self.update(entry, actor=self.director, subject="قبل الإغلاق للمُسجِّل")
        self.close(entry)
        with self.assertRaises(PermissionDenied):
            self.update(entry, subject="بعد الإغلاق")
        self.assertEqual(self.update(entry, actor=self.deputy, subject="تصحيح المعاون").subject, "تصحيح المعاون")

    def test_registrar_does_not_regain_edit_after_reopen(self):
        entry = self.register()
        self.close(entry)
        self.call("reopen", entry, "رد ناقص", actor=self.director)
        with self.assertRaises(PermissionDenied):
            self.update(entry, subject="بعد إعادة الفتح")
        with self.assertRaises(PermissionDenied):
            self.call("add_file", entry, note(), pan_attestation=True)
        self.update(entry, actor=self.director, subject="من المدير")
        # إغلاق ثانٍ لا يعيد التعديل إلى المُسجِّل
        self.close(entry)
        with self.assertRaises(PermissionDenied):
            self.update(entry, subject="بعد الإغلاق الثاني")

    def test_number_never_changes(self):
        entry = self.register()
        self.update(entry, number=99, year=2020, dated_on=None, status=Status.CLOSED, created_by=self.director)
        entry.refresh_from_db()
        self.assertEqual((entry.reference, entry.dated_on), (f"18/{today().year}", today()))
        self.assertEqual((entry.status, entry.created_by), (Status.REGISTERED, self.registrar))

    def test_edit_does_not_touch_classification_or_engagement(self):
        """لهما إجراءان مستقلان بصلاحيتيهما، فلا يُخفَّض التصنيف من نموذج التعديل."""
        entry = self.register(engagement=self.engagement, actor=self.member_auditor)
        self.update(entry, actor=self.member_auditor, classification=Classification.PUBLIC, engagement=None)
        entry.refresh_from_db()
        self.assertEqual((entry.classification, entry.engagement), (Classification.SECRET, self.engagement))

    def test_edit_event_names_changed_fields_with_old_and_new(self):
        entry = self.register(their_number="5")
        self.update(entry, their_number="6", subject="طلب بيانات")
        event = self.events("incoming_updated").get()
        self.assertEqual(event.detail["changes"], {"their_number": ["5", "6"]})
        self.update(entry, their_number="6")
        self.assertEqual(self.events("incoming_updated").count(), 1, "لا حدث بلا تغيير")

    def test_edit_keeps_the_same_validation(self):
        entry = self.register([], no_file_reason="سبب")
        for fields in (
            {"subject": TEST_CARD},
            {"received_on": today() + timedelta(days=1)},
            {"party_name": ""},
            {"no_file_reason": ""},
        ):
            with self.subTest(**fields), self.assertRaises(ValidationError):
                self.update(entry, **{"no_file_reason": "سبب", **fields})

    def test_entity_deactivated_after_registration_does_not_block_edit(self):
        party = {"party_type": PartyType.INTERNAL, "party_entity": self.entity}
        entry = self.register(**party)
        type(self.entity).objects.filter(pk=self.entity.pk).update(is_active=False)
        self.assertEqual(self.update(entry, **party, notes="ملاحظة").notes, "ملاحظة")

    def test_out_of_scope_entry_is_404_for_every_action(self):
        entry = self.register(actor=self.director)
        row = entry.files.get()
        for name, target, args in (
            ("update_incoming", entry, (self.data(),)),
            ("close_incoming", entry, ("سبب",)),
            ("reopen", entry, ("سبب",)),
            ("reclassify", entry, (Classification.TOP_SECRET, Circulation.LIMITED)),
            ("link_engagement", entry, (self.engagement.pk,)),
            ("withdraw_file", row, ("سبب",)),
        ):
            with self.subTest(name), self.assertRaises(Http404):
                self.call(name, target, *args, actor=self.other_head)
        with self.assertRaises(Http404):
            self.call("add_file", entry, note(), pan_attestation=True, actor=self.other_head)

    def test_outgoing_entries_are_not_handled_here(self):
        letter = self.outgoing(created_by=self.director)
        for name, args in (
            ("update_incoming", (self.data(),)),
            ("close_incoming", ("سبب",)),
            ("reopen", ("سبب",)),
            ("reclassify", (Classification.TOP_SECRET, Circulation.LIMITED)),
            ("link_engagement", (self.engagement.pk,)),
        ):
            with self.subTest(name), self.assertRaises(Http404):
                self.call(name, letter, *args, actor=self.director)


class CloseAndReopenTests(IncomingTestCase):
    def test_close_requires_reason_and_refer_permission(self):
        entry = self.register()
        with self.assertRaises(PermissionDenied):
            self.close(entry, actor=self.registrar)
        for reason in ("", "   ", f"بطاقة {TEST_CARD}"):
            with self.subTest(reason=reason), self.assertRaises(ValidationError):
                self.close(entry, reason)
        closed = self.close(entry)
        self.assertEqual((closed.status, closed.closed_by, closed.close_reason), (Status.CLOSED, self.director, "للحفظ والعلم"))
        self.assertIsNotNone(closed.closed_at)
        self.assertEqual(self.events("incoming_closed").get().detail["reason"], "للحفظ والعلم")
        with self.assertRaises(ValidationError):
            self.close(entry)
        self.assertEqual(self.events("incoming_closed").count(), 1)

    def test_supervisor_closes_what_he_sees(self):
        entry = self.register(actor=self.division_head)
        self.assertEqual(self.close(entry, actor=self.division_head).status, Status.CLOSED)

    def test_reopen_by_head_only(self):
        entry = self.register(actor=self.division_head)
        with self.assertRaises(ValidationError):
            self.call("reopen", entry, "غير مغلق", actor=self.director)
        self.close(entry)
        with self.assertRaises(PermissionDenied):
            self.call("reopen", entry, "سبب", actor=self.division_head)
        with self.assertRaises(ValidationError):
            self.call("reopen", entry, " ", actor=self.director)
        opened = self.call("reopen", entry, "ورد ملحق", actor=self.deputy)
        self.assertEqual((opened.status, opened.reference), (Status.REGISTERED, entry.reference))
        self.assertIsNotNone(opened.reopened_at)
        self.assertEqual(self.events("entry_reopened").get().detail["reason"], "ورد ملحق")

    def test_closing_again_clears_reopened_mark(self):
        entry = self.register()
        self.close(entry)
        self.call("reopen", entry, "سبب", actor=self.director)
        self.assertIsNone(self.close(entry).reopened_at)


class ClassificationAndLinkTests(IncomingTestCase):
    def reclassify(self, entry, classification, scope=Circulation.LIMITED, actor=None):
        return self.call("reclassify", entry, classification, scope, actor=actor)

    def test_raise_classification_by_registrar(self):
        entry = self.register(classification=Classification.PUBLIC, circulation_scope=Circulation.PUBLIC)
        raised = self.reclassify(entry, Classification.RESTRICTED, Circulation.INTERNAL)
        self.assertEqual((raised.classification, raised.circulation_scope), (Classification.RESTRICTED, Circulation.INTERNAL))
        event = self.events("entry_reclassified").get()
        self.assertEqual(event.detail["old_classification"], Classification.PUBLIC)
        self.assertEqual(event.detail["new_classification"], Classification.RESTRICTED)

    def test_raising_takes_effect_at_once_even_when_closed(self):
        entry = self.register(engagement=self.engagement, actor=self.member_auditor)
        self.assertTrue(visible_entries(self.division_head).filter(pk=entry.pk).exists())
        self.close(entry)
        self.reclassify(entry, Classification.TOP_SECRET, actor=self.member_auditor)
        self.assertFalse(visible_entries(self.division_head).filter(pk=entry.pk).exists())
        self.assertTrue(visible_entries(self.member_auditor).filter(pk=entry.pk).exists())

    def test_viewer_of_the_entry_who_did_not_register_cannot_raise(self):
        entry = self.register(engagement=self.engagement, actor=self.member_auditor)
        with self.assertRaises(PermissionDenied):
            self.reclassify(entry, Classification.TOP_SECRET, actor=self.division_head)

    def test_lowering_by_head_only(self):
        entry = self.register()
        for classification, scope in (
            (Classification.PUBLIC, Circulation.LIMITED),
            (Classification.SECRET, Circulation.PUBLIC),
            (Classification.TOP_SECRET, Circulation.PUBLIC),  # رفع أحدهما لا يبرر خفض الآخر
        ):
            with self.subTest(classification=classification, scope=scope), self.assertRaises(PermissionDenied):
                self.reclassify(entry, classification, scope)
        self.assertEqual(self.reclassify(entry, Classification.PUBLIC, actor=self.deputy).classification, "public")

    def test_unknown_value_is_refused_and_no_change_writes_no_event(self):
        entry = self.register()
        with self.assertRaises(ValidationError):
            self.reclassify(entry, "x")
        with self.assertRaises(ValidationError):
            self.reclassify(entry, Classification.SECRET, "x")
        self.reclassify(entry, Classification.SECRET)
        self.assertFalse(self.events("entry_reclassified").exists())

    def test_link_after_registration_needs_refer_and_scope(self):
        entry = self.register(actor=self.division_head)
        outside = self.make_engagement(Division.FINANCIAL_AUDIT)
        with self.assertRaises(ValidationError):
            self.call("link_engagement", entry, outside.pk, actor=self.division_head)
        linked = self.call("link_engagement", entry, self.engagement.pk, actor=self.division_head)
        self.assertEqual(linked.engagement, self.engagement)
        self.assertEqual(self.events("entry_linked").get().detail["new_engagement"], str(self.engagement.pk))
        mine = self.register(actor=self.member_auditor)
        with self.assertRaises(PermissionDenied):  # المدقق لا يملك الإحالة
            self.call("link_engagement", mine, self.engagement.pk, actor=self.member_auditor)

    def test_relink_or_unlink_by_head_only(self):
        entry = self.register(actor=self.division_head, engagement=self.engagement)
        second = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
        for target in (second.pk, None):
            with self.subTest(target=target), self.assertRaises(PermissionDenied):
                self.call("link_engagement", entry, target, actor=self.division_head)
        self.assertEqual(self.call("link_engagement", entry, second.pk, actor=self.director).engagement, second)
        self.assertIsNone(self.call("link_engagement", entry, None, actor=self.deputy).engagement)

    def test_closed_entry_is_linked_by_head_only(self):
        entry = self.register(actor=self.division_head)
        self.close(entry)
        with self.assertRaises(PermissionDenied):
            self.call("link_engagement", entry, self.engagement.pk, actor=self.division_head)
        self.call("link_engagement", entry, self.engagement.pk, actor=self.director)

    def test_reopened_entry_is_linked_by_head_only(self):
        entry = self.register(actor=self.division_head)
        self.close(entry)
        self.call("reopen", entry, "سبب", actor=self.director)
        with self.assertRaises(PermissionDenied):
            self.call("link_engagement", entry, self.engagement.pk, actor=self.division_head)
        self.call("link_engagement", entry, self.engagement.pk, actor=self.deputy)

    def test_deleted_or_malformed_engagement_is_refused(self):
        entry = self.register()
        Engagement.objects.filter(pk=self.engagement.pk).update(is_deleted=True)
        for value in (self.engagement.pk, "not-a-uuid"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.call("link_engagement", entry, value, actor=self.director)


class FileActionTests(IncomingTestCase):
    def withdraw_row(self, row, reason="رُفع بالخطأ", actor=None, **kwargs):
        return self.call("withdraw_file", row, reason, actor=actor, **kwargs)

    def test_masked_copy_can_be_added_later(self):
        entry = self.register([], no_file_reason="رُفض الملف")
        row = self.call("add_file", entry, note("masked.txt"), pan_attestation=True)
        self.assertEqual((row.role, row.entry), (FileRole.ATTACHMENT, entry))
        self.assertEqual(self.call("add_file", entry, upload(), pan_attestation=True).role, FileRole.ORIGINAL)
        with self.assertRaises(PermissionDenied):
            self.call("add_file", entry, note(), pan_attestation=True, actor=self.director)

    def test_refused_added_file_leaves_nothing(self):
        entry = self.register([], no_file_reason="سبب")
        with self.assertRaises(ValidationError):
            self.call("add_file", entry, note(content=TEST_CARD.encode()), pan_attestation=True)
        self.assertEqual(self.stored(), set())

    def test_withdrawing_last_file_requires_no_file_reason(self):
        entry = self.register([upload("a.pdf"), upload("b.pdf")])
        first, last = entry.files.all()
        self.withdraw_row(first)
        for reason in ("", "  ", TEST_CARD):
            with self.subTest(reason=reason), self.assertRaises(ValidationError):
                self.withdraw_row(last, no_file_reason=reason)
        self.assertEqual(FileWithdrawal.objects.count(), 1)
        self.withdraw_row(last, no_file_reason="الأصل في الخزانة")
        entry.refresh_from_db()
        self.assertEqual(entry.no_file_reason, "الأصل في الخزانة")
        self.assertEqual(self.events("correspondence_file_withdrawn").count(), 2)

    def test_withdraw_reason_is_required_and_has_no_card_number(self):
        row = self.register([upload("a.pdf"), upload("b.pdf")]).files.first()
        for reason in ("", TEST_CARD):
            with self.subTest(reason=reason), self.assertRaises(ValidationError):
                self.withdraw_row(row, reason)

    def test_uploader_or_head_withdraws(self):
        entry = self.register([upload("a.pdf"), upload("b.pdf"), upload("c.pdf")], actor=self.member_auditor, engagement=self.engagement)
        first, second, third = entry.files.all()
        with self.assertRaises(PermissionDenied):  # يرى القيد ولم يرفع الملف
            self.withdraw_row(first, actor=self.division_head)
        self.withdraw_row(first, actor=self.member_auditor)
        self.close(entry)
        with self.assertRaises(PermissionDenied):
            self.withdraw_row(second, actor=self.member_auditor)
        self.withdraw_row(second, actor=self.deputy)
        self.call("reopen", entry, "سبب", actor=self.director)
        with self.assertRaises(PermissionDenied):  # بعد أول إغلاق لا يغيّر القيد إلا المدير ومعاونه
            self.withdraw_row(third, actor=self.member_auditor, no_file_reason="الأصل ورقي")
        entry.refresh_from_db()
        self.assertEqual(entry.no_file_reason, "")
        self.withdraw_row(third, actor=self.director, no_file_reason="الأصل ورقي")

    def test_director_and_deputy_withdraw_from_an_entry_never_closed(self):
        for user in (self.director, self.deputy):
            with self.subTest(user=user.username):
                entry = self.register()
                self.withdraw_row(entry.files.get(), actor=user, no_file_reason="الأصل ورقي")
                self.assertFalse(incoming.files.active_files(entry).exists())

    def test_withdrawn_file_is_404_for_others_and_not_withdrawn_twice(self):
        entry = self.register([upload("a.pdf"), upload("b.pdf")])
        row = entry.files.first()
        self.withdraw_row(row)
        with self.assertRaises(Http404):
            self.withdraw_row(row)
        self.close(entry)
        with self.assertRaises(ValidationError):
            self.withdraw_row(row, actor=self.director)


class DuplicateTests(IncomingTestCase):
    LETTER = {"their_number": "77/5", "their_date": today()}

    def test_same_party_number_and_date_is_reported(self):
        entry = self.register(**self.LETTER)
        self.assertEqual(list(incoming.possible_duplicates(self.registrar, self.data(**self.LETTER))), [entry])
        self.assertEqual(
            list(incoming.possible_duplicates(self.registrar, self.data(**{**self.LETTER, "their_number": " ٧٧/٥ "}))), [entry]
        )
        for other in ({"their_number": "78/5"}, {"their_date": None}, {"party_name": "جهة أخرى"}, {"party_type": "central_bank"}):
            with self.subTest(**other):
                self.assertFalse(incoming.possible_duplicates(self.registrar, self.data(**{**self.LETTER, **other})).exists())

    def test_letters_without_number_are_not_compared(self):
        self.register()
        self.assertFalse(incoming.possible_duplicates(self.registrar, self.data()).exists())

    def test_duplicate_warning_does_not_reveal_invisible_entry(self):
        self.register(actor=self.director, **self.LETTER)
        self.assertFalse(incoming.possible_duplicates(self.registrar, self.data(**self.LETTER)).exists())
        self.assertTrue(incoming.possible_duplicates(self.director, self.data(**self.LETTER)).exists())


class TopSecretAuditTests(IncomingTestCase):
    def test_events_reveal_no_subject_party_or_free_text(self):
        secret = {
            "classification": Classification.TOP_SECRET,
            "subject": "موضوع حساس",
            "party_name": "جهة حساسة",
            "notes": "ملاحظة حساسة",
        }
        before = set(AuditEvent.objects.values_list("pk", flat=True))
        entry = self.register([upload("ملف حساس.pdf"), upload("b.pdf")], **secret)
        self.call("update_incoming", entry, self.data(**{**secret, "subject": "موضوع حساس ثانٍ", "party_type": "central_bank"}))
        self.withdraw_and_close(entry)
        self.call("reopen", entry, "سبب حساس", actor=self.director)
        self.call("reclassify", entry, Classification.SECRET, Circulation.LIMITED, actor=self.director)
        events = AuditEvent.objects.exclude(pk__in=before)
        self.assertGreaterEqual(events.count(), 8)
        for event in events:
            text = json.dumps(event.detail, ensure_ascii=False)
            with self.subTest(event=event.event_code):
                for word in (*SECRET_WORDS, "central_bank", "البنك"):
                    self.assertNotIn(word, text)

    def withdraw_and_close(self, entry):
        row = entry.files.get(original_filename="ملف حساس.pdf")
        self.call("withdraw_file", row, "سبب حساس")
        self.close(entry, "سبب حساس")


@skipUnlessDBFeature("has_select_for_update")
class LockOrderTests(IncomingTestCase):
    def test_no_action_locks_a_row_after_its_first_event(self):
        entry = self.register([upload("a.pdf"), upload("b.pdf")], actor=self.division_head)
        row = entry.files.first()
        actions = {
            "register": lambda: self.register([upload("c.pdf"), upload("d.pdf")], actor=self.director, engagement=self.engagement),
            "update": lambda: self.call("update_incoming", entry, self.data(subject="آخر"), actor=self.division_head),
            "add_file": lambda: self.call("add_file", entry, upload(), pan_attestation=True, actor=self.division_head),
            "withdraw": lambda: self.call("withdraw_file", row, "سبب", actor=self.division_head),
            "link": lambda: self.call("link_engagement", entry, self.engagement.pk, actor=self.division_head),
            "reclassify": lambda: self.call("reclassify", entry, Classification.PUBLIC, Circulation.PUBLIC, actor=self.director),
            "close": lambda: self.close(entry),
            "reopen": lambda: self.call("reopen", entry, "سبب", actor=self.director),
        }
        for name, action in actions.items():
            with self.subTest(name), CaptureQueriesContext(connection) as captured:
                action()
            assert_rows_locked_before_first_event(self, captured)


class SuperuserTests(IncomingTestCase):
    def test_superuser_without_eligible_role_registers_nothing(self):
        root = make_user("root_viewer", "viewer", is_superuser=True)
        with self.assertRaises(PermissionDenied):
            self.register(actor=root)
