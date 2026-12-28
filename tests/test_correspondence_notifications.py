"""تنبيهات الوارد المحال ومهلته، وتنبيه الكتاب المعاد آلياً (docs/specs/correspondence.md §8.2 و§8.3 و§10 و§14، والمعايير 7 و15 و23)."""
import importlib
import uuid
from datetime import timedelta
from unittest import mock

from django.apps import apps as django_apps
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.correspondence import entries
from apps.correspondence.access import is_current_assignee, visible_entries
from apps.correspondence.models import Classification, Entry, Referral, Status
from apps.correspondence.numbering import today
from apps.notifications import scan as scan_module
from apps.notifications.models import EMAIL_EVENTS, Event, Notification, NotificationPreference
from apps.notifications.scan import run_scan, scan_correspondence_due
from apps.notifications.service import retry_pending_emails
from apps.ops.models import OpsStatus
from tests.base import make_role, make_user
from tests.test_correspondence_archive import JANUARY, ArchivePageTestCase
from tests.test_correspondence_commissions import THEIRS, CommissionTestCase
from tests.test_correspondence_incoming import IP
from tests.test_correspondence_referrals import ReferralMixin, ReferralTestCase

REFERRED, DUE, OVERDUE = Event.CORRESPONDENCE_REFERRED, Event.CORRESPONDENCE_DUE, Event.CORRESPONDENCE_OVERDUE
DECIDED = Event.CORRESPONDENCE_DECIDED
PREFIXES = ("", "/en")
SECRETS = {"subject": "موضوع حساس", "party_name": "جهة حساسة", "their_number": "رقم حساس", "notes": "ملاحظة حساسة"}


class NoticeMixin(ReferralMixin):
    def notified(self, event, entry=None):
        rows = Notification.objects.filter(event_code=event, target_type="correspondence")
        rows = rows if entry is None else rows.filter(target_id=str(entry.pk))
        return sorted(rows.values_list("recipient__username", flat=True))

    def scan(self, day):
        """(التنبيه، مستلمه) لكل ما أنشأه المسح الآن."""
        return sorted((row.event_code, row.recipient.username) for row in scan_correspondence_due(day))

    def notices(self, user, prefix="", **query):
        return self.as_user(user).get(prefix + reverse("notifications:list"), query)

    def shown(self, user, **query):
        """(عناوين ما في القائمة، العدّاد في الشريط العلوي)."""
        response = self.notices(user, **query)
        return [row["notification"].event_code for row in response.context["rows"]], response.context["unread_notifications_count"]


class NoticeTestCase(NoticeMixin, ReferralTestCase):
    pass


class ReferralNoticeTests(NoticeTestCase):
    def test_assignee_hears_of_each_referral(self):
        entry = self.register(actor=self.director)
        first = self.refer(entry)
        self.assertEqual(self.notified(REFERRED, entry), ["member_auditor"])
        self.assertEqual(Notification.objects.get().occurrence_key, str(first.pk))
        self.refer(entry)
        self.refer(entry, self.preparer)
        self.assertEqual(self.notified(REFERRED, entry), ["member_auditor", "member_auditor", "preparer"])

    def test_who_refers_to_himself_is_not_told(self):
        entry = self.register(actor=self.director)
        self.refer(entry, self.director)
        self.assertEqual(self.notified(REFERRED), [])

    def test_failed_notice_rolls_the_referral_back(self):
        entry = self.register(actor=self.director)
        with mock.patch("apps.notifications.service.notify", side_effect=RuntimeError("down")), self.assertRaises(RuntimeError):
            self.refer(entry)
        self.assertEqual((self.now(entry).status, Referral.objects.count()), (Status.REGISTERED, 0))

    def test_refused_referral_tells_nobody(self):
        self.assertRefused(self.register(actor=self.director), self.viewer, field="assignee")
        self.assertFalse(Notification.objects.exists())


class ScanTests(NoticeTestCase):
    def referred(self, days=2, assignee=None, **options):
        """وارد محال بمهلة بعد `days`، ومهلته."""
        due_on = today() + timedelta(days=days)
        entry = self.register(actor=options.pop("registrar", self.director))
        self.refer(entry, assignee, due_on=due_on, **options)
        return entry, due_on

    def test_reminder_and_overdue_once_each(self):
        entry, due_on = self.referred()
        day = timedelta(days=1)
        for on, expected in (
            (due_on - 2 * day, []),
            (due_on - day, [(DUE, "member_auditor")]),
            (due_on - day, []),
            (due_on, []),
            (due_on + day, [(OVERDUE, "director"), (OVERDUE, "member_auditor")]),
            (due_on + day, []),
            (due_on + 30 * day, []),
        ):
            with self.subTest(on=on):
                self.assertEqual(self.scan(on), expected)
        rows = Notification.objects.filter(event_code__in=[DUE, OVERDUE])
        self.assertEqual(set(rows.values_list("occurrence_key", "due_date")), {(str(self.now(entry).current_referral_id), due_on)})

    def test_part_of_the_periodic_scan(self):
        _entry, due_on = self.referred()
        run_scan(due_on + timedelta(days=1))
        self.assertEqual(self.notified(OVERDUE), ["director", "member_auditor"])

    def test_due_today_is_accepted_and_late_only_tomorrow(self):
        _entry, due_on = self.referred(days=0)
        self.assertEqual(self.scan(due_on), [])
        self.assertEqual(self.scan(due_on + timedelta(days=1)), [(OVERDUE, "director"), (OVERDUE, "member_auditor")])

    def test_no_deadline_no_notice(self):
        self.refer(self.register(actor=self.director))
        self.assertEqual(self.scan(today() + timedelta(days=400)), [])

    def test_new_referral_same_date_notifies_again(self):
        entry, due_on = self.referred()
        reminder, late = due_on - timedelta(days=1), due_on + timedelta(days=1)
        self.scan(reminder), self.scan(late)
        self.refer(entry, due_on=due_on, instructions="توجيه جديد")
        self.assertEqual(self.scan(reminder), [(DUE, "member_auditor")])
        self.assertEqual(self.scan(late), [(OVERDUE, "director"), (OVERDUE, "member_auditor")])
        self.assertEqual(self.scan(late), [])

    def test_missed_scan_day(self):
        """لم يُشغَّل المسح أياماً: التجاوز في أول مسح بعدها، ولا تذكير بمهلة فاتت."""
        _entry, due_on = self.referred()
        self.assertEqual(self.scan(due_on + timedelta(days=5)), [(OVERDUE, "director"), (OVERDUE, "member_auditor")])
        self.assertEqual(self.scan(due_on + timedelta(days=6)), [])
        self.assertEqual(self.notified(DUE), [])

    def test_closed_and_reassigned_not_notified(self):
        (closed, due_on), (moved, _due_on) = self.referred(), self.referred()
        self.close(closed)
        self.refer(moved, self.preparer, due_on=due_on + timedelta(days=30), actor=self.deputy)
        late = due_on + timedelta(days=1)
        self.assertEqual(self.scan(due_on - timedelta(days=1)), [])
        self.assertEqual(self.scan(late), [])
        # أُعيد فتحه محالاً ومهلته فائتة: ينبَّه الآن
        entries.reopen(closed.pk, "لم يكتمل", actor=self.director, ip=IP)
        self.assertEqual(self.scan(late), [(OVERDUE, "director"), (OVERDUE, "member_auditor")])
        self.assertEqual(self.scan(late + timedelta(days=30)), [(OVERDUE, "deputy"), (OVERDUE, "preparer")])

    def test_who_referred_to_himself_is_told_of_the_deadline_once(self):
        entry, due_on = self.referred(assignee=self.director)
        self.assertEqual(self.scan(due_on - timedelta(days=1)), [(DUE, "director")])
        self.assertEqual(self.scan(due_on + timedelta(days=1)), [(OVERDUE, "director")])
        self.assertEqual(Notification.objects.filter(target_id=str(entry.pk)).count(), 2)

    def test_muted_and_ineligible_recipients(self):
        """المُسكِت والمعطّل والمنقول ومن تغيّر دوره وبقي في شعبته: لا ينبَّهون، ومن أحال ينبَّه وحده."""
        original = User.objects.filter(pk=self.member_auditor.pk).values("is_active", "is_deleted", "division", "role_id").get()
        for name, change in (
            ("muted", None),
            ("disabled", {"is_active": False}),
            ("deleted", {"is_deleted": True}),
            ("moved", {"division": "control"}),
            ("role", {"role": make_role("viewer")}),
        ):
            with self.subTest(name):
                entry, due_on = self.referred()
                preference = None
                if change:
                    User.objects.filter(pk=self.member_auditor.pk).update(**change)
                else:
                    preference = NotificationPreference.objects.create(user=self.member_auditor, disabled_events=[DUE, OVERDUE])
                if name == "role":  # المفتاح `visible_entries` لا الشعبة وحدها
                    self.assertTrue(is_current_assignee(User.objects.get(pk=self.member_auditor.pk), self.now(entry)))
                self.assertEqual(self.scan(due_on - timedelta(days=1)), [])
                self.assertEqual(self.scan(due_on + timedelta(days=1)), [(OVERDUE, "director")])
                User.objects.filter(pk=self.member_auditor.pk).update(**original)
                if preference:
                    preference.delete()
                self.close(entry)

    def test_moved_assignee_who_still_sees_the_entry_is_not_told(self):
        """سجّل القيد فيراه بعد نقله، لكنه لم يعد المُحال إليه."""
        entry, due_on = self.referred(assignee=self.registrar, registrar=self.registrar)
        moved = self.move(self.registrar)
        self.assertTrue(visible_entries(moved).filter(pk=entry.pk).exists())
        self.assertEqual(self.scan(due_on - timedelta(days=1)), [])
        self.assertEqual(self.scan(due_on + timedelta(days=1)), [(OVERDUE, "director")])

    def test_muting_referrals_only(self):
        NotificationPreference.objects.create(user=self.member_auditor, disabled_events=[REFERRED])
        _entry, due_on = self.referred()
        self.assertEqual(self.notified(REFERRED), [])
        self.assertEqual(self.scan(due_on - timedelta(days=1)), [(DUE, "member_auditor")])

    def test_who_referred_and_lost_sight_is_not_told(self):
        entry, due_on = self.referred(assignee=self.division_head)
        self.refer(entry, self.member_auditor, due_on=due_on, actor=self.division_head)
        self.assertFalse(visible_entries(self.division_head).filter(pk=entry.pk).exists())
        self.assertEqual(self.scan(due_on + timedelta(days=1)), [(OVERDUE, "member_auditor")])

    def unreachable(self, **options):
        """وارد مضت مهلته ولا يصل تجاوزه إلى المُحال إليه (نُقل) ولا إلى من أحاله (سقطت رؤيته)."""
        entry, due_on = self.referred(assignee=self.division_head, **options)
        self.refer(entry, self.member_auditor, due_on=due_on, actor=self.division_head)
        self.move(self.member_auditor)
        return entry, due_on + timedelta(days=1)

    def test_overdue_that_reaches_nobody_goes_to_the_directors_once(self):
        gone = make_user("gone_head", "head")
        User.objects.filter(pk=gone.pk).update(is_active=False)
        _entry, late = self.unreachable()
        self.assertEqual(self.scan(late - timedelta(days=2)), [])  # التذكير لصاحبه وحده
        self.assertEqual(self.scan(late), [(OVERDUE, "deputy"), (OVERDUE, "director")])
        make_user("later_head", "head")
        self.assertEqual(self.scan(late + timedelta(days=9)), [])

    def test_fallback_follows_visibility_and_muting(self):
        NotificationPreference.objects.create(user=self.deputy, disabled_events=[OVERDUE])
        _entry, late = self.unreachable()
        self.assertEqual(self.scan(late), [(OVERDUE, "director")])

    def test_muting_alone_is_not_an_empty_list(self):
        for user in (self.member_auditor, self.director):
            NotificationPreference.objects.create(user=user, disabled_events=[OVERDUE])
        _entry, due_on = self.referred()
        self.assertEqual(self.scan(due_on + timedelta(days=1)), [])
        self.assertEqual(self.notified(OVERDUE), [])

    def test_who_was_told_before_is_enough(self):
        """وصل التجاوز إلى صاحبه ثم نُقل هو ومن أحاله: لا يُعاد تنبيه الإحالة نفسها إلى المدير."""
        entry, due_on = self.referred(assignee=self.division_head)
        self.refer(entry, self.member_auditor, due_on=due_on, actor=self.division_head)
        self.assertEqual(self.scan(due_on + timedelta(days=1)), [(OVERDUE, "member_auditor")])
        self.move(self.member_auditor)
        self.assertEqual(self.scan(due_on + timedelta(days=2)), [])

    def test_one_failure_does_not_stop_the_scan(self):
        entries_, due_on = [], None
        for _ in range(3):
            entry, due_on = self.referred()
            entries_.append(entry)
        broken = sorted(entries_, key=lambda entry: entry.pk)[0]
        real = scan_module.notify_correspondence_overdue

        def fail(entry):
            if entry.pk == broken.pk:
                real(entry)
                raise RuntimeError("موضوع حساس")
            return real(entry)

        late = due_on + timedelta(days=1)
        with (
            mock.patch.object(scan_module, "notify_correspondence_overdue", side_effect=fail),
            mock.patch.object(scan_module, "scan_storage_capacity", return_value=[]) as storage,
            mock.patch.object(scan_module, "retry_emails", return_value=0) as emails,
            mock.patch.object(scan_module.timezone, "localdate", return_value=late),
            self.assertLogs("apps.notifications.scan", "ERROR") as logs,
            self.assertRaises(RuntimeError) as caught,
        ):
            call_command("notifications_scan")
        self.assertEqual((storage.call_count, emails.call_count), (1, 1))
        for entry in entries_:  # وما كتبته الفاشلة تراجع معها
            self.assertEqual(self.notified(OVERDUE, entry), [] if entry == broken else ["director", "member_auditor"])
        row = OpsStatus.objects.get(component="notifications_scan")
        self.assertEqual(row.status, "failed")
        text = " ".join([*logs.output, str(caught.exception), row.detail])
        self.assertIn(str(self.now(broken).current_referral_id), text)
        self.assertNotIn("حساس", text)
        self.assertEqual(self.scan(late), [(OVERDUE, "director"), (OVERDUE, "member_auditor")])  # تعوّضها في المسح التالي

    def test_scan_writes_no_event_and_changes_no_entry(self):
        entry, due_on = self.referred()
        before = Entry.objects.filter(pk=entry.pk).values().get(), AuditEvent.objects.count()
        self.scan(due_on + timedelta(days=1))
        self.assertEqual((Entry.objects.filter(pk=entry.pk).values().get(), AuditEvent.objects.count()), before)


class ScanInJanuaryTests(NoticeMixin, ArchivePageTestCase):
    def test_last_year_entry_overdue(self):
        entry = self.register(actor=self.director)
        referral = self.refer(entry, due_on=today() + timedelta(days=11))
        self.assertEqual((referral.due_on.year, self.now(entry).year), (2026, 2026))
        self.at(JANUARY)
        created = [row for row in run_scan()[0] if row.target_type == "correspondence"]
        self.assertEqual(sorted((row.event_code, row.recipient.username) for row in created), [(OVERDUE, "director"), (OVERDUE, "member_auditor")])
        self.assertEqual(self.scan(today()), [])


class ContentTests(NoticeTestCase):
    def test_no_subject_in_notice(self):
        """العنوان وعدد القيد وحدهما، في القائمة والصف والبريد."""
        for classification in (Classification.SECRET, Classification.TOP_SECRET):
            entry = self.register(actor=self.director, party_type="external", party_entity=None, classification=classification, **SECRETS)
            due_on = today() + timedelta(days=1)
            with self.captureOnCommitCallbacks(execute=True):
                self.refer(entry, due_on=due_on, instructions="توجيه حساس")
                self.scan(due_on - timedelta(days=1)), self.scan(due_on + timedelta(days=1))
            for user, titles in (
                (self.member_auditor, {"": ["أُحيل إليك وارد", "بقي يوم على مهلة وارد محال إليك", "تجاوز مهلة وارد محال"], "/en": [
                    "Incoming letter referred to you", "One day left for an incoming letter referred to you", "Referred incoming letter is overdue"]}),
                (self.director, {"": ["تجاوز مهلة وارد محال"], "/en": ["Referred incoming letter is overdue"]}),
            ):
                for prefix in PREFIXES:
                    response = self.notices(user, prefix)
                    self.assertNotContains(response, "حساس")
                    self.assertContains(response, reverse("correspondence:entry_detail", args=[entry.pk]))
                    self.assertContains(response, self.now(entry).reference)
                    for title in titles[prefix]:
                        self.assertContains(response, title)
        for row in Notification.objects.values():
            self.assertNotIn("حساس", str(row))
        self.assertEqual((retry_pending_emails(), mail.outbox), (0, []))
        self.assertFalse({REFERRED, DUE, OVERDUE} & EMAIL_EVENTS)

    def test_new_types_can_be_muted_from_the_profile(self):
        for prefix, label in (("", "تجاوز مهلة وارد محال"), ("/en", "Referred incoming letter is overdue")):
            page = self.as_user(self.preparer).get(prefix + reverse("accounts:profile"))
            self.assertContains(page, label)
            for event in (REFERRED, DUE, OVERDUE):
                self.assertContains(page, f'value="{event}"')
        chosen = [value for value in Event.values if value != REFERRED]
        self.as_user(self.preparer).post(reverse("notifications:preferences"), {"events": chosen})
        self.refer(self.register(actor=self.director), self.preparer)
        self.assertEqual(self.notified(REFERRED), [])


class OldNoticeTests(NoticeTestCase):
    def test_old_notice_disappears_after_reassignment(self):
        entry = self.register(actor=self.director)
        self.refer(entry)
        Notification.objects.create(recipient=self.member_auditor, event_code=Event.TASK_OVERDUE)
        self.assertEqual(self.shown(self.member_auditor), ([Event.TASK_OVERDUE, REFERRED], 2))
        self.refer(entry, self.preparer)
        for prefix in PREFIXES:
            for show in ("unread", "all"):
                with self.subTest(prefix=prefix, show=show):
                    response = self.notices(self.member_auditor, prefix, show=show)
                    self.assertEqual([row["notification"].event_code for row in response.context["rows"]], [Event.TASK_OVERDUE])
                    self.assertEqual(response.context["page_obj"].paginator.count, 1)
                    self.assertEqual(response.context["unread_notifications_count"], 1)
                    self.assertNotContains(response, str(entry.pk))
                    self.assertNotContains(response, self.now(entry).reference)
        self.assertEqual(self.shown(self.preparer), ([REFERRED], 1))

    def test_hidden_notice_is_neither_read_nor_counted(self):
        entry = self.register(actor=self.director)
        self.refer(entry)
        self.refer(entry, self.preparer)
        row = Notification.objects.get(recipient=self.member_auditor)
        client = self.as_user(self.member_auditor)
        self.assertEqual(client.post(reverse("notifications:read", args=[row.pk])).status_code, 404)
        client.post(reverse("notifications:read_all"))
        row.refresh_from_db()
        self.assertIsNone(row.read_at)
        self.assertFalse(AuditEvent.objects.filter(event_code__in=["notification_read", "notifications_all_read"]).exists())
        # ومن يراه الآن يعلّمه، ويعود ما حُجب إن عاد القيد إليه
        self.refer(entry, self.member_auditor)
        self.assertEqual(self.shown(self.member_auditor), ([REFERRED, REFERRED], 2))
        client.post(reverse("notifications:read_all"))
        self.assertEqual(self.shown(self.member_auditor), ([], 0))
        self.assertEqual(AuditEvent.objects.get(event_code="notifications_all_read").detail["marked"], 2)

    def test_notice_goes_with_every_loss_of_sight(self):
        self.refer(self.register(actor=self.director))
        for name, change in (("moved", {"division": "control"}), ("role", {"role": make_role("viewer")})):
            original = User.objects.filter(pk=self.member_auditor.pk).values("division", "role_id").get()
            User.objects.filter(pk=self.member_auditor.pk).update(**change)
            with self.subTest(name):
                self.assertEqual(self.shown(User.objects.get(pk=self.member_auditor.pk)), ([], 0))
            User.objects.filter(pk=self.member_auditor.pk).update(**original)
        self.assertEqual(self.shown(User.objects.get(pk=self.member_auditor.pk)), ([REFERRED], 1))

    def test_unknown_target_is_hidden(self):
        for target in (str(uuid.uuid4()), "ليس معرّفاً", ""):
            Notification.objects.create(recipient=self.director, event_code=REFERRED, target_type="correspondence", target_id=target)
        self.assertEqual(self.shown(self.director), ([], 0))

    def test_queries_do_not_grow_with_notices(self):
        def count():
            client = self.as_user(self.member_auditor)
            with CaptureQueriesContext(connection) as captured:
                client.get(reverse("notifications:list"))
            return len(captured)

        def register_queries():
            client = self.as_user(self.member_auditor)
            with CaptureQueriesContext(connection) as captured:
                client.get(reverse("accounts:profile"))
            return sum('FROM "correspondence_entry"' in query["sql"] for query in captured)

        self.refer(self.register(actor=self.director))
        before, counter = count(), register_queries()
        self.assertEqual(counter, 1)  # العدّاد: استعلام رؤية واحد للدفعة
        for _ in range(6):
            self.refer(self.register(actor=self.director))
        self.assertEqual((count(), register_queries()), (before, counter))


class UnreadCounterTests(NoticeTestCase):
    def test_read_notices_are_not_looked_up(self):
        """العدّاد و«تعليم الكل» لا يفحصان رؤية ما قُرئ."""
        def looked_up(method, url):
            client = self.as_user(self.member_auditor)
            with CaptureQueriesContext(connection) as captured:
                getattr(client, method)(url)
            return sum('FROM "correspondence_entry"' in query["sql"] for query in captured)

        profile, read_all = reverse("accounts:profile"), reverse("notifications:read_all")
        self.refer(self.register(actor=self.director))
        self.assertEqual(looked_up("get", profile), 1)
        self.as_user(self.member_auditor).post(read_all)
        self.assertEqual(looked_up("get", profile), 0)
        self.assertEqual(looked_up("post", read_all), 0)
        self.assertEqual(self.shown(self.member_auditor, show="all"), ([REFERRED], 0))


class ReopenMessageTests(NoticeTestCase):
    def reopened(self, entry, prefix="", user=None):
        url = prefix + reverse("correspondence:entry_reopen", args=[entry.pk])
        response = self.as_user(user or self.director).post(url, {"reason": "ورد ملحق"}, follow=True)
        return " ".join(str(message) for message in response.context["messages"])

    def test_message_names_the_assignee_and_nobody_is_told(self):
        User.objects.filter(pk=self.member_auditor.pk).update(full_name="موظف أول")
        entry = self.register(actor=self.director)
        self.refer(entry)
        before = Notification.objects.count()
        for prefix, texts in (
            ("", ("أُعيد فتح القيد", "عاد محالاً إلى موظف أول", "لتنبيهه أحِل الوارد إليه من جديد")),
            ("/en", ("referred to موظف أول again", "To notify them, refer the letter to them again")),
        ):
            self.close(entry)
            message = self.reopened(entry, prefix)
            for text in texts:
                with self.subTest(prefix=prefix, text=text):
                    self.assertIn(text, message)
        self.assertEqual(Notification.objects.count(), before)
        self.refer(entry)
        self.assertEqual(Notification.objects.count(), before + 1)

    def test_other_reopenings_keep_the_plain_message(self):
        plain = self.register(actor=self.director)
        self.close(plain)
        self.assertEqual(self.reopened(plain), "أُعيد فتح القيد.")
        mine = self.register(actor=self.director)
        self.refer(mine, self.director)
        self.close(mine)
        self.assertEqual(self.reopened(mine), "أُعيد فتح القيد.")  # المُحال إليه هو من أعاد فتحه


class ReturnedLetterTests(NoticeMixin, CommissionTestCase):
    def pending_letter(self, **fields):
        """(الوارد المكلِّف، مهمته، كتاب بدئها وقد قدّمه مُعدّه)."""
        received, engagement = self.commissioned(**fields)
        self.add_member(engagement, self.member_auditor)
        letter = self.draft(engagement=engagement)
        self.update(letter, self.member_auditor, addressee="جهة معدّلة")
        letter = self.submitted(letter, self.member_auditor)
        Notification.objects.all().delete()
        return received, engagement, letter

    def test_preparer_hears_that_the_letter_came_back(self):
        for name, act in (
            ("raise", lambda received: self.raise_level(received)),
            ("unlink", lambda received: self.link(received, None)),
        ):
            with self.subTest(name):
                received, _engagement, letter = self.pending_letter()
                act(received)
                self.assertEqual(self.fresh(letter).status, Status.DRAFT)
                # المدير هو الفاعل وقد أنشأ المسودة ببدء المهمة، فلا ينبَّه بفعله
                self.assertEqual(self.notified(DECIDED, letter), ["member_auditor"])
                page = self.notices(self.member_auditor).content.decode()
                self.assertNotIn(THEIRS, page)
                self.assertNotIn(received.reference, page)
                self.assertNotIn(self.fresh(letter).return_reason, page)
                self.assertNotIn(THEIRS, str(list(Notification.objects.values())))

    def test_preparer_who_lost_sight_is_not_told(self):
        received, _engagement, letter = self.pending_letter()
        User.objects.filter(pk=self.member_auditor.pk).update(role=make_role("viewer"))
        self.raise_level(received)
        self.assertEqual(self.notified(DECIDED, letter), [])

    def test_letter_that_was_still_a_draft_tells_nobody(self):
        received, engagement = self.commissioned()
        self.add_member(engagement, self.member_auditor)
        self.update(self.draft(engagement=engagement), self.member_auditor, addressee="جهة معدّلة")
        Notification.objects.all().delete()
        self.raise_level(received)
        self.assertFalse(Notification.objects.exists())


class MigrationGuardTests(NoticeTestCase):
    """هجرة أنواع التنبيهات تُعكس أولاً، فترفض قبل أي تغيير متى وُجد شيء من بيانات المرحلة."""

    def reverse(self):
        migration = importlib.import_module("apps.notifications.migrations.0010_correspondence_deadline_events").Migration
        self.assertIn(("correspondence", "0009_commissions"), migration.dependencies)
        migration.operations[-1].reverse_code(django_apps, None)

    def test_refused_once_anything_of_the_stage_exists(self):
        entry = self.register(actor=self.director)
        self.reverse()
        with self.assertRaisesRegex(RuntimeError, "0007"):
            Notification.objects.create(recipient=self.director, event_code=DUE, target_type="correspondence", target_id=str(entry.pk))
            self.reverse()
        Notification.objects.all().delete()
        self.reverse()
        self.refer(entry, self.director)  # بلا تنبيه
        self.assertFalse(Notification.objects.exists())
        with self.assertRaisesRegex(RuntimeError, "0007"):
            self.reverse()
