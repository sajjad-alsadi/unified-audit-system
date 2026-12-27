"""إحالة الوارد لموظف واحد بمهلة، ورؤيته وإغلاقه وسجل إحالاته (docs/specs/correspondence.md §8.2 و§10، والمعايير 9 و15 و23)."""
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

from apps.accounts.models import Division, Permission, User, UserPermission
from apps.auditlog.models import AuditEvent
from apps.correspondence import referrals
from apps.correspondence.access import can_edit_record, is_current_assignee, visible_entries
from apps.correspondence.models import Classification, Direction, Entry, Referral, Status
from apps.correspondence.numbering import today
from apps.correspondence.referrals import assignable, refer
from tests.base import assert_rows_locked_before_first_event, make_user
from tests.test_correspondence_archive import DECEMBER, JANUARY, ArchivePageTestCase
from tests.test_correspondence_files import PNG, TEST_CARD, upload
from tests.test_correspondence_incoming import IP
from tests.test_correspondence_views import ViewTestCase

INSTRUCTIONS = "أعدّ مسودة الرد"
TOP_SECRET = {"classification": Classification.TOP_SECRET}


class ReferralMixin:
    """الإحالة كما يطلبها من فتح الصفحة الآن؛ و`seen` لمن فتحها قبل ذلك."""

    def refer(self, entry, assignee=None, *, actor=None, due_on=None, instructions="", **options):
        seen = options["seen"] if "seen" in options else Entry.objects.get(pk=entry.pk).current_referral_id
        return refer(
            entry.pk,
            assignee=assignee or self.member_auditor,
            instructions=instructions,
            due_on=due_on,
            seen_referral_id=seen,
            actor=actor or self.director,
            ip=IP,
        )

    def now(self, row):
        return type(row).objects.get(pk=row.pk)

    def move(self, user, division=Division.CONTROL):
        """ينقل المستخدم إلى شعبة أخرى بدوره وصلاحياته نفسها، ويعيده كما تقرؤه الجلسة التالية."""
        User.objects.filter(pk=user.pk).update(division=division)
        return User.objects.get(pk=user.pk)

    def assertRefused(self, entry, *args, error=ValidationError, field=None, **kwargs):
        before = list(Entry.objects.filter(pk=entry.pk).values()), Referral.objects.count(), AuditEvent.objects.count()
        with self.assertRaises(error) as caught:
            self.refer(entry, *args, **kwargs)
        after = list(Entry.objects.filter(pk=entry.pk).values()), Referral.objects.count(), AuditEvent.objects.count()
        self.assertEqual(after, before)
        if field:
            self.assertEqual(list(caught.exception.message_dict), [field])
        return caught.exception


class ReferralTestCase(ReferralMixin, ViewTestCase):
    pass


class ReferTests(ReferralTestCase):
    def test_refer_shows_entry_to_assignee_only(self):
        entry = self.register(actor=self.registrar)
        before = self.who_sees(entry)
        referral = self.refer(entry, due_on=today() + timedelta(days=5), instructions=f"  {INSTRUCTIONS}  ")
        entry = self.now(entry)
        self.assertEqual((entry.status, entry.current_referral), (Status.REFERRED, referral))
        self.assertEqual(
            (referral.entry, referral.assignee, referral.referred_by, referral.division, referral.instructions, referral.due_on),
            (entry, self.member_auditor, self.director, Division.IT_PAYMENT_SYSTEMS, INSTRUCTIONS, today() + timedelta(days=5)),
        )
        self.assertEqual(self.who_sees(entry), before | {"member_auditor"})
        self.assertEqual(before, {"director", "deputy", "other_auditor"})

    def test_reassignment_drops_previous_access(self):
        entry = self.register(actor=self.director)
        row = entry.files.get()
        self.refer(entry, self.member_auditor)
        self.assertEqual(self.get(self.member_auditor, "entry_detail", entry.pk).status_code, 200)
        self.assertEqual(self.get(self.member_auditor, "file_download", row.pk).status_code, 200)
        self.refer(entry, self.preparer)
        self.assertEqual(self.listed(self.member_auditor), set())
        self.assertEqual({tab["count"] for tab in self.get(self.member_auditor, "entry_list").context["tabs"]}, {0})
        # رابط القيد هو ما يحمله أي تنبيه قديم
        for name, target in (("entry_detail", entry), ("file_download", row), ("file_preview", row), ("incoming_refer", entry)):
            with self.subTest(name):
                self.assertEqual(self.get(self.member_auditor, name, target.pk).status_code, 404)
        self.assertEqual(self.post(self.member_auditor, "incoming_close", entry.pk, data={"preset": "keep"}).status_code, 404)
        self.assertEqual(self.listed(self.preparer), {entry})

    def test_previous_registrar_keeps_access(self):
        entry = self.register(actor=self.registrar)
        self.refer(entry, self.registrar)
        self.refer(entry, self.preparer)
        self.assertSees(self.registrar, entry)
        self.assertFalse(is_current_assignee(self.registrar, self.now(entry)))

    def test_supervisor_refers_within_division_only(self):
        entry = self.register(actor=self.division_head)
        self.assertEqual(set(assignable(self.division_head)), {self.division_head, self.member_auditor, self.other_auditor})
        self.assertRefused(entry, self.preparer, actor=self.division_head, field="assignee")
        self.assertRefused(entry, self.director, actor=self.division_head, field="assignee")
        self.refer(entry, self.member_auditor, actor=self.division_head)
        self.refer(entry, self.division_head, actor=self.division_head)
        self.assertEqual(self.now(entry).current_referral.assignee, self.division_head)

    def test_director_refers_to_any_eligible_account(self):
        everyone = {user for user in self.users.values() if user.username not in ("viewer", "sysadmin", "auditee")}
        self.assertEqual(set(assignable(self.director)), everyone)
        self.assertEqual(set(assignable(self.deputy)), everyone)

    def test_supervisor_without_division_refers_to_nobody(self):
        self.assertFalse(assignable(self.move(self.division_head, "")).exists())

    def test_auditor_cannot_refer(self):
        entry = self.register(actor=self.registrar)
        self.assertRefused(entry, actor=self.registrar, error=PermissionDenied)
        self.assertEqual(self.get(self.registrar, "incoming_refer", entry.pk).status_code, 403)
        self.assertEqual(self.post(self.registrar, "incoming_refer", entry.pk).status_code, 403)
        self.assertNotContains(self.get(self.registrar, "entry_detail", entry.pk), reverse("correspondence:incoming_refer", args=[entry.pk]))
        self.refer(entry, self.registrar)
        self.assertRefused(entry, self.registrar, actor=self.registrar, error=PermissionDenied)

    def test_auditor_with_a_granted_permission_has_nobody_to_refer_to(self):
        """المنح لا يوسّع النطاق (§10): من لا يرأس شعبة ولا قسماً لا يحيل إلى زملائه."""
        UserPermission.objects.create(user=self.registrar, permission=Permission.objects.get(code="correspondence.refer"))
        granted = User.objects.get(pk=self.registrar.pk)
        entry = self.register(actor=self.registrar)
        self.assertFalse(assignable(granted).exists())
        self.assertRefused(entry, self.registrar, actor=granted, error=PermissionDenied)
        self.assertEqual(self.get(granted, "incoming_refer", entry.pk).status_code, 403)

    def test_ineligible_or_inactive_assignee_refused(self):
        entry = self.register(actor=self.director)
        User.objects.filter(pk=self.preparer.pk).update(is_active=False)
        User.objects.filter(pk=self.reviewer.pk).update(is_deleted=True)
        messages = {
            str(self.assertRefused(entry, user, field="assignee"))
            for user in (self.viewer, self.sysadmin, self.auditee, self.preparer, self.reviewer, User(pk=uuid.uuid4()))
        }
        self.assertEqual(len(messages), 1)  # لا يُميَّز المعطّل ممن لا وجود له
        self.assertRefused(entry, self.preparer, actor=self.director, field="assignee")
        with self.assertRaises(ValidationError):
            refer(entry.pk, assignee=None, instructions="", due_on=None, seen_referral_id=None, actor=self.director, ip=IP)

    def test_past_due_date_refused(self):
        entry = self.register(actor=self.director)
        self.assertRefused(entry, due_on=today() - timedelta(days=1), field="due_on")

    def test_due_today_is_not_overdue(self):
        entry = self.register(actor=self.director)
        self.refer(entry, due_on=today())
        entry = self.now(entry)
        tomorrow = today() + timedelta(days=1)
        self.assertFalse(entry.is_overdue)
        self.assertFalse(Entry.objects.overdue(today()).exists())
        self.assertEqual(Entry.objects.overdue(tomorrow).get(), entry)
        with mock.patch("apps.correspondence.models.timezone.localdate", return_value=tomorrow):
            self.assertTrue(entry.is_overdue)
            self.close(entry)
            self.assertFalse(self.now(entry).is_overdue)
        self.assertFalse(Entry.objects.overdue(tomorrow).exists())

    def test_referral_without_due_date_is_never_overdue(self):
        entry = self.register(actor=self.director)
        self.refer(entry)
        self.assertFalse(self.now(entry).is_overdue)
        self.assertFalse(Entry.objects.overdue(today() + timedelta(days=900)).exists())

    def test_text_is_checked(self):
        entry = self.register(actor=self.director)
        self.assertRefused(entry, instructions="ن" * 1001, field="instructions")
        self.assertRefused(entry, instructions=f"رقم {TEST_CARD}", field="instructions")
        self.refer(entry, instructions="ن" * 1000)

    def test_registrar_cannot_edit_after_referral(self):
        entry = self.register([upload("a.pdf"), upload("b.png", PNG, "image/png")], actor=self.registrar)
        row = entry.files.first()
        self.assertTrue(can_edit_record(self.registrar, entry))
        self.refer(entry, self.registrar)  # ولو أُحيل إليه هو
        for action in (
            lambda: self.call("update_incoming", entry, self.data(subject="آخر")),
            lambda: self.call("add_file", entry, upload(), pan_attestation=True),
            lambda: self.call("withdraw_file", row, "سبب"),
        ):
            with self.assertRaises(PermissionDenied):
                action()
        self.assertEqual(self.get(self.registrar, "incoming_edit", entry.pk).status_code, 403)
        self.call("update_incoming", entry, self.data(subject="صوّبه المدير"), actor=self.director)
        self.call("withdraw_file", row, "رُفع بالخطأ", actor=self.deputy)
        self.assertEqual(self.now(entry).subject, "صوّبه المدير")

    def test_assignee_closes_with_reason(self):
        entry = self.register(actor=self.director)
        self.refer(entry, self.member_auditor)
        with self.assertRaises(ValidationError):
            self.close(entry, reason=" ", actor=self.member_auditor)
        self.close(entry, reason="أُنجز المطلوب", actor=self.member_auditor)
        entry = self.now(entry)
        self.assertEqual((entry.status, entry.closed_by, entry.close_reason), (Status.CLOSED, self.member_auditor, "أُنجز المطلوب"))
        self.assertSees(self.member_auditor, entry)  # يبقى يراه بعد إغلاقه

    def test_only_the_current_assignee_or_a_referrer_closes(self):
        entry = self.register(actor=self.registrar)
        self.refer(entry, self.member_auditor)
        with self.assertRaises(PermissionDenied):
            self.close(entry, actor=self.registrar)
        with self.assertRaises(Http404):
            self.close(entry, actor=self.preparer)
        self.close(entry, actor=self.deputy)
        with self.assertRaisesMessage(ValidationError, "مغلق"):
            self.close(entry, actor=self.member_auditor)

    def test_reopen_returns_to_referred(self):
        entry, plain = self.register(actor=self.director), self.register(actor=self.director)
        referral = self.refer(entry, self.member_auditor)
        for row in (entry, plain):
            self.close(row)
            self.call("reopen", row, "ورد ملحق", actor=self.director)
        self.assertEqual((self.now(entry).status, self.now(entry).current_referral), (Status.REFERRED, referral))
        self.assertEqual(self.now(plain).status, Status.REGISTERED)
        self.close(entry, actor=self.member_auditor)

    def test_closed_entry_is_not_referred(self):
        entry = self.register(actor=self.director)
        self.close(entry)
        self.assertRefused(entry)

    def test_stale_referral_refused(self):
        entry = self.register(actor=self.director)
        first = self.refer(entry, self.member_auditor)
        self.assertRefused(entry, self.preparer, seen=None)
        second = self.refer(entry, self.preparer, seen=first.pk)
        self.assertRefused(entry, self.member_auditor, seen=first.pk)
        self.assertRefused(entry, self.member_auditor, seen="ليس معرّفاً")
        self.assertEqual(self.refer(entry, seen=str(second.pk)).assignee, self.member_auditor)

    def test_new_due_date_is_a_new_referral_and_history_stays(self):
        entry = self.register(actor=self.director)
        first = self.refer(entry, due_on=today())
        second = self.refer(entry, due_on=today() + timedelta(days=3), actor=self.deputy)
        self.assertCountEqual(entry.referrals.all(), [first, second])
        self.assertEqual(self.now(entry).current_referral, second)

    def test_outgoing_and_unseen_entries_are_404(self):
        hidden = self.register(actor=self.director)
        for target in (self.outgoing(), Entry(pk=uuid.uuid4())):
            with self.assertRaises(Http404):
                self.refer(target, seen=None)
        with self.assertRaises(Http404):
            self.refer(hidden, actor=self.division_head)

    def test_top_secret_visible_to_assignee(self):
        entry = self.register(actor=self.director, engagement=self.engagement, **TOP_SECRET)
        self.assertEqual(self.who_sees(entry), {"director", "deputy"})
        self.refer(entry, self.member_auditor)
        self.assertEqual(self.who_sees(entry), {"director", "deputy", "member_auditor"})

    def test_moved_assignee_loses_access(self):
        entry = self.register(actor=self.director)
        self.refer(entry, self.member_auditor)
        moved = self.move(self.member_auditor)
        self.assertEqual((moved.role, moved.has_permission("correspondence.view")), (self.member_auditor.role, True))
        self.assertSees(moved)
        self.assertFalse(is_current_assignee(moved, self.now(entry)))
        self.assertFalse(Entry.objects.referred_to(moved).exists())
        self.assertEqual(self.now(entry).status, Status.REFERRED)  # ويبقى ظاهراً لمن أحاله ليعيد إحالته
        self.refer(entry, moved)
        self.assertSees(moved, entry)

    def test_disabled_assignee_loses_access(self):
        entry = self.register(actor=self.director)
        self.refer(entry, self.member_auditor)
        User.objects.filter(pk=self.member_auditor.pk).update(role=self.viewer.role)
        self.assertSees(User.objects.get(pk=self.member_auditor.pk))

    def test_moved_assignee_who_registered_cannot_close(self):
        entry = self.register(actor=self.registrar)
        self.refer(entry, self.registrar)
        moved = self.move(self.registrar)
        self.assertSees(moved, entry)
        with self.assertRaises(PermissionDenied):
            self.close(entry, actor=moved)
        self.assertNotContains(self.get(moved, "entry_detail", entry.pk), "تأكيد الإغلاق")

    def test_instructions_not_in_audit_detail(self):
        entry = self.register(actor=self.director, subject="موضوع حساس", party_name="جهة حساسة")
        first = self.refer(entry, self.member_auditor, instructions="توجيه حساس")
        second = self.refer(entry, self.preparer, due_on=today(), instructions="توجيه حساس")
        events = list(self.events("incoming_referred").order_by("created_at"))
        self.assertEqual(
            [event.detail for event in events],
            [
                {
                    "entry_reference": entry.reference,
                    "referral_id": str(row.pk),
                    "assignee_id": str(row.assignee_id),
                    "due_on": due,
                    "previous_assignee_id": previous,
                }
                for row, due, previous in ((first, None, None), (second, today().isoformat(), str(self.member_auditor.pk)))
            ],
        )
        self.assertEqual({(event.actor, event.object_id, event.ip_address) for event in events}, {(self.director, str(entry.pk), IP)})
        self.assertNotIn("حساس", json.dumps([event.detail for event in events], ensure_ascii=False))

    def test_failed_event_undoes_the_referral(self):
        entry = self.register(actor=self.director)
        with mock.patch.object(referrals, "record", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.refer(entry)
        self.assertEqual((self.now(entry).status, Referral.objects.count()), (Status.REGISTERED, 0))

    @skipUnlessDBFeature("has_select_for_update")
    def test_no_row_is_locked_after_the_first_event(self):
        entry = self.register(actor=self.director)
        with CaptureQueriesContext(connection) as captured:
            self.refer(entry)
        assert_rows_locked_before_first_event(self, captured)


class ReferralModelTests(ReferralTestCase):
    """الحماية في النموذج؛ ومثلها في القاعدة في test_correspondence_postgres."""

    def setUp(self):
        super().setUp()
        self.entry, self.another = self.register(actor=self.director), self.register(actor=self.director)
        self.referral, self.foreign = self.refer(self.entry), self.refer(self.another)

    def test_referrals_never_change(self):
        for action in (
            lambda: self.referral.save(),
            lambda: self.referral.delete(),
            lambda: Referral.objects.update(due_on=today()),
            lambda: Referral.objects.all().delete(),
        ):
            with self.assertRaises(ValidationError):
                action()

    def test_current_referral_belongs_to_the_entry_itself(self):
        entry, draft = self.now(self.entry), self.outgoing()
        for row in (entry, draft):
            row.current_referral = self.foreign
            with self.subTest(row.direction), self.assertRaises(ValidationError):
                row.save()
        with self.assertRaises(ValidationError):
            self.incoming(current_referral=self.foreign)

    def test_a_referral_is_never_forgotten(self):
        """لو أُفرغت لعاد التعديل إلى المُسجِّل."""
        entry = self.now(self.entry)
        entry.current_referral = None
        with self.assertRaises(ValidationError):
            entry.save()

    def test_queryset_update_does_not_write_it(self):
        for value in (None, self.referral):
            with self.assertRaises(ValidationError):
                Entry.objects.filter(pk=self.entry.pk).update(current_referral=value)

    def test_database_ties_the_status_to_the_referral(self):
        plain = self.register(actor=self.director)
        rows = Entry._base_manager.filter
        for pk, values in (
            (plain.pk, {"status": Status.REFERRED}),
            (self.entry.pk, {"current_referral": None}),
            (self.outgoing().pk, {"current_referral": self.referral}),
        ):
            with self.subTest(values=values), self.assertRaises(Exception) as caught, transaction.atomic():
                rows(pk=pk).update(**values)
            if connection.vendor != "postgresql":  # وهناك قد يسبق المحفِّز القيد
                self.assertIsInstance(caught.exception, IntegrityError)


class ReferralPageTests(ReferralTestCase):
    def url(self, entry):
        return reverse("correspondence:incoming_refer", args=[entry.pk])

    def form(self, **fields):
        return {"assignee": str(self.member_auditor.pk), "instructions": "", "due_on": "", "seen_referral_id": "", **fields}

    def test_refer_from_the_page(self):
        entry = self.register(actor=self.director)
        self.assertContains(self.get(self.director, "entry_detail", entry.pk), self.url(entry))
        page = self.get(self.director, "incoming_refer", entry.pk)
        self.assertContains(page, 'name="assignee"')
        due = today() + timedelta(days=2)
        response = self.post(
            self.director, "incoming_refer", entry.pk, data=self.form(due_on=due.strftime("%Y/%m/%d"), instructions=INSTRUCTIONS), follow=True
        )
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        referral = self.now(entry).current_referral
        self.assertEqual((referral.assignee, referral.due_on, referral.instructions), (self.member_auditor, due, INSTRUCTIONS))
        self.assertContains(response, INSTRUCTIONS)
        self.assertContains(response, due.strftime("%Y/%m/%d"))

    def test_referring_away_an_entry_seen_only_by_referral_returns_to_the_register(self):
        """المدير يحيل إلى مسؤول الشعبة، وهذا إلى موظف: تسقط رؤية المسؤول بإحالته هو، فلا يُفتح له 404 بعد نجاحها."""
        register, message = reverse("correspondence:entry_list"), "أُحيل الوارد إلى"
        for prefix in ("", "/en"):
            for editor in (False, True):
                with self.subTest(prefix=prefix, editor=editor):
                    entry = self.register(actor=self.director)
                    seen = self.refer(entry, self.division_head).pk
                    client, data = self.as_user(self.division_head), self.form(seen_referral_id=str(seen))
                    response = client.post(prefix + self.url(entry), data, headers={"X-UAS-Editor": "1"} if editor else {})
                    self.assertEqual(self.now(entry).current_referral.assignee, self.member_auditor)
                    self.assertNotIn(entry, visible_entries(self.division_head))
                    self.assertEqual(response.json()["saved"] if editor else response.url, prefix + register)
                    page = client.get(prefix + register)
                    self.assertContains(page, "Incoming mail referred to" if prefix else message)

    def test_who_still_sees_the_entry_returns_to_it(self):
        for editor in (False, True):
            with self.subTest(editor=editor):
                entry = self.register(actor=self.division_head)
                response = self.as_user(self.division_head).post(
                    self.url(entry), self.form(), headers={"X-UAS-Editor": "1"} if editor else {}
                )
                self.assertEqual(
                    response.json()["saved"] if editor else response.url, reverse("correspondence:entry_detail", args=[entry.pk])
                )

    def test_form_carries_the_referral_it_showed(self):
        entry = self.register(actor=self.director)
        first = self.refer(entry, self.member_auditor)
        page = self.get(self.director, "incoming_refer", entry.pk).content.decode()
        self.assertRegex(page, rf'name="seen_referral_id"[^>]*value="{first.pk}"')
        self.refer(entry, self.preparer)
        stale = self.post(self.director, "incoming_refer", entry.pk, data=self.form(seen_referral_id=str(first.pk)))
        self.assertEqual(stale.status_code, 200)
        self.assertEqual(self.now(entry).current_referral.assignee, self.preparer)
        # يُعرض من أُحيل إليه الآن، ويصلح الإرسال التالي على ما رآه
        self.assertContains(stale, "أُحيل هذا القيد بعد فتح النافذة")
        seen = re.search(r'name="seen_referral_id"[^>]*value="([^"]+)"', stale.content.decode())[1]
        self.assertEqual(self.post(self.director, "incoming_refer", entry.pk, data=self.form(seen_referral_id=seen)).status_code, 302)

    def test_errors_stay_in_the_form(self):
        entry = self.register(actor=self.director)
        past = (today() - timedelta(days=1)).strftime("%Y/%m/%d")
        for fields, name in (({"due_on": past}, "due_on"), ({"assignee": str(self.viewer.pk)}, "assignee"), ({"assignee": ""}, "assignee")):
            with self.subTest(name):
                response = self.post(self.director, "incoming_refer", entry.pk, data=self.form(**fields))
                self.assertEqual(list(response.context["form"].errors), [name])
        self.assertFalse(Referral.objects.exists())

    def test_choices_are_the_assignable_accounts(self):
        entry = self.register(actor=self.division_head)
        form = self.get(self.division_head, "incoming_refer", entry.pk).context["form"]
        self.assertEqual(set(form.fields["assignee"].queryset), set(assignable(self.division_head)))

    def test_closed_entry_opens_no_form(self):
        entry = self.register(actor=self.director)
        self.close(entry)
        response = self.as_user(self.director).get(self.url(entry), follow=True)
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertNotContains(response, self.url(entry))

    def test_history_shows_every_referral_newest_first(self):
        entry = self.register(actor=self.director)
        self.refer(entry, self.member_auditor, instructions="التوجيه الأول")
        self.refer(entry, self.preparer, instructions="التوجيه الثاني", due_on=today())
        for prefix, heading in (("", "الإحالات"), ("/en", "Referrals")):
            page = self.as_user(self.preparer).get(prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
            self.assertContains(page, heading)
            text = page.content.decode()
            self.assertLess(text.index("التوجيه الثاني"), text.index("التوجيه الأول"))
        self.assertNotContains(self.get(self.director, "entry_detail", self.register(actor=self.director).pk), "الإحالات")

    def test_assignee_sees_the_close_button(self):
        entry = self.register(actor=self.director)
        self.refer(entry, self.member_auditor)
        page = self.get(self.member_auditor, "entry_detail", entry.pk)
        self.assertContains(page, "تأكيد الإغلاق")
        self.assertNotContains(page, self.url(entry))
        self.post(self.member_auditor, "incoming_close", entry.pk, data={"preset": "keep"})
        self.assertEqual(self.now(entry).closed_by, self.member_auditor)

    def tab(self, user):
        return next(tab for tab in self.get(user, "entry_list").context["tabs"] if tab["label"] == "المحال إليّ")

    def test_my_referrals_tab_counts_and_lists_what_is_still_open(self):
        mine, done, other = (self.register(actor=self.director) for _ in range(3))
        self.refer(mine), self.refer(done), self.refer(other, self.preparer)
        self.close(done)
        tab = self.tab(self.member_auditor)
        self.assertEqual(tab["count"], 1)
        response = self.as_user(self.member_auditor).get(tab["url"])
        self.assertEqual(list(response.context["page_obj"].object_list), [mine])
        self.assertEqual([row["label"] for row in response.context["tabs"] if row["active"]], ["المحال إليّ"])
        self.assertEqual(self.listed(self.member_auditor), {mine, done})
        self.assertContains(response, '<input type="hidden" name="referred" value="1">')
        self.assertEqual((self.tab(self.director)["count"], self.tab(self.preparer)["count"]), (0, 1))

    def test_registering_or_seeing_it_otherwise_is_not_a_referral(self):
        entry = self.register(actor=self.registrar)
        self.refer(entry, self.registrar)
        self.assertEqual(self.tab(self.move(self.registrar))["count"], 0)

    def test_empty_tab_says_so(self):
        self.register(actor=self.director)
        for prefix, text in (("", "لا وارد محال إليك الآن."), ("/en", "Nothing is referred to you now.")):
            page = self.as_user(self.director).get(f"{prefix}{reverse('correspondence:entry_list')}", {"referred": "1"})
            self.assertContains(page, text)

    def test_overdue_filter_and_mark(self):
        late, on_time = self.register(actor=self.director), self.register(actor=self.director)
        self.refer(late, due_on=today()), self.refer(on_time, due_on=today() + timedelta(days=9))
        tomorrow = today() + timedelta(days=1)
        with mock.patch("apps.correspondence.views.today", return_value=tomorrow), mock.patch(
            "apps.correspondence.models.timezone.localdate", return_value=tomorrow
        ):
            self.assertEqual(self.listed(self.director, overdue="1"), {late})
            self.assertContains(self.get(self.director, "entry_list"), '<span class="badge" data-variant="destructive">متأخر</span>', count=1)
            self.assertContains(self.get(self.director, "entry_detail", late.pk), '<span class="badge" data-variant="destructive">متأخر</span>')
            self.assertNotContains(self.get(self.director, "entry_detail", on_time.pk), "متأخر</span>")
        self.assertEqual(self.listed(self.director, overdue="1"), set())

    def test_query_count_does_not_grow_with_referrals(self):
        def queries(name):
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(self.get(self.director, name).status_code, 200)
            return len(captured)

        def add():
            self.refer(self.register(actor=self.director), due_on=today())

        add()
        queries("entry_list")
        before = queries("entry_list")
        add(), add()
        self.assertEqual(queries("entry_list"), before)


class ReferralInJanuaryTests(ReferralMixin, ArchivePageTestCase):
    def test_referred_entry_of_last_year_stays_current(self):
        entry = self.register(actor=self.registrar)
        self.refer(entry, self.member_auditor)
        self.at(JANUARY)
        entry = self.now(entry)
        self.assertFalse(entry.is_archived)
        response = self.get(self.member_auditor, "entry_list")
        self.assertEqual(list(response.context["previous"]), [entry])
        mine = self.get(self.member_auditor, "entry_list", query={"referred": "1"})
        self.assertEqual([*self.rows(mine), *mine.context["previous"]], [entry])
        self.assertIn(1, [tab["count"] for tab in mine.context["tabs"] if tab["label"] == "المحال إليّ"])
        self.refer(entry, self.preparer)
        self.on_incoming("close_incoming", entry, "انتهى", actor=self.preparer)
        self.assertTrue(self.now(entry).is_archived)

    def test_tab_with_only_previous_years_is_not_empty(self):
        entry = self.register(actor=self.director)
        self.refer(entry)
        self.at(JANUARY)
        self.assertEmptyTab(entry, False)
        self.refer(entry, self.preparer)
        self.assertEmptyTab(entry, True)

    def test_query_count_does_not_grow_with_closed_referrals(self):
        """الأرشيف وسنته وتبويب «المراسلات»، بواردات أُحيلت ثم أُغلقت."""
        urls = {
            "archive": reverse("correspondence:archive"),
            "year": reverse("correspondence:archive_year", args=[2026]),
            "year_en": "/en" + reverse("correspondence:archive_year", args=[2026]),  # يعرض اسم الجهة الإنكليزي من صفها
            "tab": reverse("engagements:engagement_detail", args=[self.engagement.pk]) + "?tab=letters",
        }

        def add():
            self.at(DECEMBER)
            entry = self.register(
                actor=self.director, engagement=self.engagement, party_type="internal", party_entity=self.entity
            )
            self.refer(entry, due_on=today())
            self.on_incoming("close_incoming", entry, "انتهى")
            self.refer(self.register(actor=self.director, engagement=self.engagement), due_on=today())  # وقائمة في التبويب
            self.at(JANUARY)
            self.assertTrue(self.now(entry).is_archived)
            return entry

        def queries(name):
            client = self.as_user(self.director)
            with CaptureQueriesContext(connection) as captured:
                response = client.get(urls[name])
            self.assertEqual(response.status_code, 200)
            return len(captured), response

        first = add()
        for name in urls:
            queries(name)
        before = {name: queries(name)[0] for name in urls}
        entries_ = [first, add(), add()]
        for name in urls:
            with self.subTest(name):
                count, response = queries(name)
                self.assertEqual(count, before[name])
                if name != "archive":  # صفحة السنوات بلا قيود
                    for entry in entries_:
                        self.assertContains(response, reverse("correspondence:entry_detail", args=[entry.pk]))

    def assertEmptyTab(self, entry, empty):
        for prefix, text in (("", "لا وارد محال إليك الآن."), ("/en", "Nothing is referred to you now.")):
            for headers in ({}, {"HX-Request": "true"}):  # الصفحة كلها، ونتائجها وحدها
                with self.subTest(prefix=prefix, headers=headers, empty=empty):
                    url = prefix + reverse("correspondence:entry_list")
                    page = self.as_user(self.member_auditor).get(url, {"referred": "1"}, headers=headers)
                    self.assertContains(page, text, count=int(empty))
                    self.assertContains(page, entry.subject, count=int(not empty))

    def test_archived_entry_is_not_referred(self):
        entry = self.closed()
        self.at(JANUARY)
        self.assertIn("مؤرشف", str(self.assertRefused(entry)))
        self.assertFalse(visible_entries(self.director).filter(direction=Direction.INCOMING).exclude(pk=entry.pk).exists())
