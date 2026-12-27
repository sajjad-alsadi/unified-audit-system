"""قائمة نواقص الكتب وإغلاق بنودها، واستثناء ما سبق الميزة (docs/specs/correspondence.md §6.1 و§6.4 و§14)."""
import json
from unittest import mock, skipUnless

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.http import Http404
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Division, User
from apps.auditlog.models import AuditEvent
from apps.correspondence import template_versions
from apps.correspondence.engagement_letters import (
    CancelOutcome,
    create_start_draft,
    engagement_letters,
    letter_needed,
    request_letter,
)
from apps.correspondence.gaps import dismiss_gap, has_gap_list, missing_letters
from apps.correspondence.models import Classification, Entry, GapDismissal, Kind, LetterTemplate
from apps.engagements.models import Engagement, EngagementStatus, next_sequence
from apps.universe.models import AuditableEntity
from tests.base import assert_rows_locked_before_first_event, make_user, race, seed_letter_templates
from tests.test_correspondence_engagement_letters import CANCELLATION, CREATE_LABEL, REFUSAL, EngagementLetterTestCase
from tests.test_correspondence_files import TEST_CARD
from tests.test_correspondence_outgoing import IP

START = Kind.START.value
REASON = "أُبلغت الجهة بكتاب ورقي سابق"
GAPS = "النواقص"
DISMISS = "إغلاق البند"
SECRET = {"classification": Classification.TOP_SECRET}


class GapTestCase(EngagementLetterTestCase):
    def new(self, division=Division.IT_PAYMENT_SYSTEMS, **fields):
        """مهمة بدأت بلا كتاب."""
        return self.started(self.make_engagement(division), **fields)

    def found(self, user=None):
        """{(المهمة، النوع): المسودة} كما يراها المستخدم."""
        rows = missing_letters(User.objects.get(pk=(user or self.director).pk))
        found = {(row.engagement.pk, row.kind): row.draft for row in rows}
        self.assertEqual(len(found), len(rows))
        return found

    def dismiss(self, engagement, kind=START, reason=REASON, actor=None):
        actor = User.objects.get(pk=(actor or self.director).pk)
        return dismiss_gap(engagement.pk, kind, reason, actor=actor, ip=IP)

    def assertNotDismissed(self, engagement, kind=START, error=ValidationError, **kwargs):
        before = (list(GapDismissal.objects.values()), AuditEvent.objects.count())
        with self.assertRaises(error) as caught:
            self.dismiss(engagement, kind, **kwargs)
        self.assertEqual((list(GapDismissal.objects.values()), AuditEvent.objects.count()), before)
        return caught.exception

    def list_url(self):
        return reverse("correspondence:gap_list")

    def dismiss_url(self, engagement, kind=START):
        return reverse("correspondence:gap_dismiss", args=[engagement.pk, kind])

    def list_page(self, user, prefix="", **query):
        response = self.as_user(user).get(prefix + self.list_url(), query)
        self.assertEqual(response.status_code, 200)
        return response


class MissingLettersTests(GapTestCase):
    def test_each_condition(self):
        """حالات §6.4: متى يظهر البند، ومتى يحمل مسودته، ومتى يزول."""
        self.assertEqual(self.found(), {})  # مهمة مخططة
        engagement = self.started()
        key, cancelled_key = (engagement.pk, START), (engagement.pk, CANCELLATION)
        self.assertEqual(self.found(), {key: None})
        draft = self.draft(engagement=engagement)
        self.assertEqual(self.found(), {key: draft})
        self.submitted(draft, self.director)
        self.assertEqual(self.found(), {key: draft})
        start = self.approve(draft)
        self.assertEqual(self.found(), {})
        self.mark_cancelled(engagement)
        self.assertEqual(self.found(), {cancelled_key: None})
        self.handle(engagement)
        letter = self.cancellation_letter(engagement)
        self.assertEqual(self.found(), {cancelled_key: letter})
        self.approve(self.submitted(letter, self.director))
        self.assertEqual(self.found(), {})
        self.assertEqual(Entry.objects.get(pk=start.pk).number, start.number)

    def test_cancelled_letter_returns_the_gap(self):
        engagement = self.started()
        self.call("cancel", self.approved_start(engagement), "لم يخرج", actor=self.director)
        self.assertEqual(self.found(), {(engagement.pk, START): None})

    def test_statuses_after_start_and_engagements_without_a_gap(self):
        running = [self.new(status=status) for status in ("in_progress", "under_review", "reporting", "completed")]
        self.new(status=EngagementStatus.CANCELLED)  # أُلغيت ولا كتاب بدء مرقّم لها
        Engagement.objects.filter(pk=self.new().pk).update(is_deleted=True)
        with_draft_left = self.new()
        self.draft(engagement=with_draft_left)
        self.mark_cancelled(with_draft_left)
        self.assertEqual(set(self.found()), {(engagement.pk, START) for engagement in running})

    def test_failed_draft_appears_and_retry_does_not_repeat(self):
        """المعيار 18: فشل إنشاء المسودة لا يمنع البدء، ويظهر نقصها، وزره ينشئ كتاباً واحداً."""
        with mock.patch("apps.engagements.views.create_start_draft", side_effect=RuntimeError("تعطل")):
            with self.assertLogs("apps.engagements", "ERROR"):
                self.start()
        engagement = Engagement.objects.get(pk=self.engagement.pk)
        self.assertEqual(engagement.status, EngagementStatus.IN_PROGRESS)
        self.assertEqual(self.found(), {(engagement.pk, START): None})
        page = self.list_page(self.director)
        self.assertContains(page, f'action="{self.request_url()}"')
        self.as_user(self.director).post(self.request_url())
        entry = self.letters().get()
        self.assertEqual(self.found(), {(engagement.pk, START): entry})
        page = self.list_page(self.director)
        self.assertNotContains(page, f'action="{self.request_url()}"')
        self.assertContains(page, reverse("correspondence:entry_detail", args=[entry.pk]))
        with self.assertRaisesMessage(ValidationError, REFUSAL):
            self.request(self.director)
        self.assertEqual(self.letters().get(), entry)

    def test_hidden_letter_shows_no_gap(self):
        """المعيار 20: ما حُجب كتابه أو مسودته غائب كله، في القائمة وعددها وصفحة المهمة ورفض الخادم."""
        plain = self.new()
        baseline = self.list_page(self.division_head)
        drafted, numbered, missing, cancelled = (self.new(**SECRET) for _ in range(4))
        self.draft(engagement=drafted)
        self.approved_start(numbered)
        self.approved_start(missing)
        self.mark_cancelled(missing)
        self.cancelled_with_letter(cancelled)
        self.assertEqual(
            set(self.found()),
            {(plain.pk, START), (drafted.pk, START), (missing.pk, CANCELLATION), (cancelled.pk, CANCELLATION)},
        )
        self.assertEqual(self.found(self.division_head), {(plain.pk, START): None})
        page = self.list_page(self.division_head)
        self.assertEqual(self.tab_labels(page), self.tab_labels(baseline))
        for engagement in (drafted, numbered, missing, cancelled):
            self.assertNotContains(page, str(engagement.pk))
            for kind in (START, CANCELLATION):
                with self.assertRaisesMessage(ValidationError, REFUSAL):
                    self.request(self.division_head, engagement, kind)

    def tab_labels(self, response):
        return [(tab["label"], tab["count"]) for tab in response.context["tabs"] if tab["url"] == self.list_url()]

    def test_supervisor_sees_own_division_only(self):
        """شعبته وحدها، ولو كان عضواً في فريق مهمة من شعبة أخرى يرى كتبها."""
        own, other = self.new(), self.new(self.other_head.division)
        self.add_member(other, self.division_head)
        self.assertEqual(set(self.found(self.division_head)), {(own.pk, START)})
        self.assertEqual(set(self.found(self.other_head)), {(other.pk, START)})
        for user in (self.director, self.deputy):
            self.assertEqual(set(self.found(user)), {(own.pk, START), (other.pk, START)})
        User.objects.filter(pk=self.division_head.pk).update(division="")
        self.assertEqual(self.found(self.division_head), {})

    def test_auditor_has_no_list(self):
        self.started()
        for user in (self.member_auditor, self.viewer, self.sysadmin, self.auditee):
            with self.subTest(user=user.username):
                self.assertFalse(has_gap_list(user))
                self.assertEqual(self.found(user), {})
                self.assertEqual(self.as_user(user).get(self.list_url()).status_code, 403)
        for name in ("entry_list", "archive"):
            self.assertNotContains(self.get(self.member_auditor, name), GAPS)
            self.assertContains(self.get(self.division_head, name), f"{GAPS} (1)")

    def test_button_and_gap_share_one_condition(self):
        """زر الصفحة وقبول الخادم = بند بلا مسودة، في كل حال."""
        states = [self.new() for _ in range(5)]
        self.draft(engagement=states[1])
        self.approved_start(states[2])
        self.approved_start(states[3])
        self.mark_cancelled(states[3])
        self.dismiss(states[4])
        found = self.found()
        for engagement in states:
            for kind in (START, CANCELLATION):
                gap = (engagement.pk, kind) in found and found[engagement.pk, kind] is None
                self.assertEqual(letter_needed(self.director, engagement, kind), gap)

    def test_query_count_is_constant(self):
        def queries():
            user = User.objects.get(pk=self.division_head.pk)
            with CaptureQueriesContext(connection) as captured:
                rows = missing_letters(user)
                [(row.engagement.engagement_number, str(row.engagement), row.draft and row.draft.subject) for row in rows]
            return len(captured), len(rows)

        def add():
            self.new()
            self.draft(engagement=self.new())
            missing = self.new()
            self.approved_start(missing)
            self.mark_cancelled(missing)

        add()
        one, rows = queries()
        self.assertEqual(rows, 3)
        for _ in range(3):
            add()
        self.assertEqual(queries(), (one, 12))
        # عدد التبويب يُحسب في صفحات السجل كلها
        def pages():
            counts = {}
            for name in ("gap_list", "entry_list", "archive"):
                with CaptureQueriesContext(connection) as captured:
                    self.assertContains(self.get(self.director, name), GAPS)
                counts[name] = len(captured)
            return counts

        few = pages()
        for _ in range(3):
            add()
        self.assertEqual(pages(), few)


class DismissTests(GapTestCase):
    def test_dismissal_needs_reason_and_approver(self):
        engagement = self.started()
        for reason in ("", "   ", None, "س" * 1001, f"بطاقة {TEST_CARD}"):
            with self.subTest(reason=reason):
                self.assertNotDismissed(engagement, reason=reason)
        for user in (self.division_head, self.member_auditor, self.viewer, self.sysadmin, self.auditee):
            with self.subTest(user=user.username):
                self.assertNotDismissed(engagement, error=PermissionDenied, actor=user)
                self.assertEqual(self.as_user(user).get(self.dismiss_url(engagement)).status_code, 403)
                self.assertEqual(self.as_user(user).post(self.dismiss_url(engagement), {"reason": REASON}).status_code, 403)
        self.assertFalse(GapDismissal.objects.exists())
        row = self.dismiss(engagement, actor=self.deputy)
        self.assertEqual((row.engagement, row.kind, row.reason, row.by), (engagement, START, REASON, self.deputy))
        self.assertEqual(self.found(), {})

    def test_event_carries_the_gap_without_the_reason(self):
        engagement = self.started()
        row = self.dismiss(engagement)
        event = self.events("letter_gap_dismissed").get()
        self.assertEqual((event.actor, event.object_type, event.object_id), (self.director, "GapDismissal", str(row.pk)))
        self.assertEqual(
            event.detail,
            {"engagement_id": str(engagement.pk), "engagement_number": engagement.engagement_number, "kind": START},
        )
        self.assertNotIn(REASON, json.dumps(event.detail, ensure_ascii=False))

    def test_event_does_not_tell_scoped_readers_of_a_hidden_letter(self):
        """بند الإلغاء يعني وجود كتاب بدء مرقّم، وقد يكون محجوباً: تفاصيل حدثه لمن يرى السجل كله."""
        engagement = self.new(**SECRET)
        self.approved_start(engagement)
        self.mark_cancelled(engagement)
        self.dismiss(engagement, CANCELLATION)
        event = self.events("letter_gap_dismissed").get()
        url = reverse("auditlog:detail", args=[event.pk])
        self.assertContains(self.as_user(self.director).get(url), engagement.engagement_number)
        self.assertNotContains(self.as_user(self.division_head).get(url), engagement.engagement_number)

    def test_failed_event_undoes_the_dismissal(self):
        engagement = self.started()
        with mock.patch("apps.correspondence.gaps.auditlog.record", side_effect=RuntimeError("تعطل السجل")):
            with self.assertRaises(RuntimeError):
                self.dismiss(engagement)
        self.assertFalse(GapDismissal.objects.exists())
        self.assertEqual(set(self.found()), {(engagement.pk, START)})

    def test_only_an_open_gap_without_a_draft_is_dismissed(self):
        planned = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
        self.assertNotDismissed(planned)
        engagement = self.started()
        self.assertNotDismissed(engagement, CANCELLATION)
        self.assertNotDismissed(engagement, "report", error=Http404)
        draft = self.draft(engagement=engagement)
        self.assertIn("مسودة", self.assertNotDismissed(engagement).messages[0])
        self.submitted(draft, self.director)
        self.assertIn("مسودة", self.assertNotDismissed(engagement).messages[0])
        self.approve(draft)
        self.assertNotDismissed(engagement)
        other = self.new()
        self.dismiss(other)
        self.assertNotDismissed(other)
        Engagement.objects.filter(pk=(deleted := self.new()).pk).update(is_deleted=True)
        self.assertNotDismissed(deleted, error=Http404)

    def test_dismissed_gap_stops_every_way_of_creating_the_letter(self):
        engagement = self.started()
        self.assertContains(self.tab(self.division_head), CREATE_LABEL)
        self.dismiss(engagement)
        self.assertNotContains(self.tab(self.division_head), CREATE_LABEL)
        self.assertFalse(engagement_letters(self.director, engagement).can_create_start)
        for user in (self.director, self.division_head):
            self.assertRefused(self.request, user, engagement)
            with self.assertRaisesMessage(ValidationError, REFUSAL):
                self.request(user, engagement)
        self.assertIsNone(create_start_draft(engagement.pk, actor=self.director, ip=IP))
        cancelled = self.new()
        self.approved_start(cancelled)
        self.mark_cancelled(cancelled)
        self.dismiss(cancelled, CANCELLATION)
        self.assertEqual(self.handle(cancelled), CancelOutcome.NOTHING)
        self.assertRefused(self.request, self.director, cancelled, CANCELLATION)
        self.assertFalse(self.letters(cancelled).filter(purpose=CANCELLATION).exists())

    def test_dismissing_one_kind_leaves_the_other(self):
        """من أُغلق بند بدئه لا كتاب بدء له فلا يلزمه كتاب إلغاء، وإغلاق مهمة لا يمس غيرها."""
        first, second = self.new(), self.new()
        self.dismiss(first)
        self.assertEqual(set(self.found()), {(second.pk, START)})
        self.approved_start(second)
        self.mark_cancelled(first)
        self.mark_cancelled(second)
        self.assertEqual(set(self.found()), {(second.pk, CANCELLATION)})

    def test_rows_are_append_only(self):
        row = self.dismiss(self.started())
        row.reason = "غيره"
        for action in (row.save, row.delete, GapDismissal.objects.all().delete, lambda: GapDismissal.objects.update(reason="x")):
            with self.assertRaises(ValidationError):
                action()
        self.assertEqual(GapDismissal.objects.get().reason, REASON)
        cancelled = self.new()
        for fields in ({"kind": START, "engagement": row.engagement, "by": self.director}, {"kind": CANCELLATION, "engagement": cancelled}):
            with self.subTest(fields), self.assertRaises(IntegrityError), transaction.atomic():
                GapDismissal.objects.bulk_create([GapDismissal(reason=REASON, **fields)])

    def test_dismissal_is_never_saved_without_its_actor(self):
        """الفارغ لما كتبه الترحيل وحده، وهو لا يمر بـ`save`."""
        for engagement, kind in ((self.started(), START), (self.new(), CANCELLATION)):
            with self.subTest(kind=kind), self.assertRaises(ValidationError):
                GapDismissal.objects.create(engagement=engagement, kind=kind, reason=REASON)
        self.assertFalse(GapDismissal.objects.exists())

    @skipUnlessDBFeature("has_select_for_update")
    def test_the_engagement_is_locked_before_the_check(self):
        engagement = self.started()
        with CaptureQueriesContext(connection) as captured:
            self.dismiss(engagement)
        assert_rows_locked_before_first_event(self, captured)
        queries = [query["sql"] for query in captured.captured_queries]
        lock = next(i for i, sql in enumerate(queries) if " FOR UPDATE" in sql)
        self.assertIn('FROM "engagements_engagement"', queries[lock])
        self.assertLess(lock, next(i for i, sql in enumerate(queries) if 'correspondence_gapdismissal' in sql))


class DismissalTabTests(GapTestCase):
    """سبب إغلاق البند في تبويب «المراسلات» لمن يرى سجل البريد كله وحده."""

    def test_reason_actor_and_time_are_for_who_sees_the_whole_register(self):
        engagement = self.started()
        plain = self.tab_html(self.division_head)
        row = self.dismiss(engagement, actor=self.deputy)
        for user in (self.director, self.deputy):
            with self.subTest(user=user.username):
                page = self.tab_html(user)
                for text in (REASON, "بند مغلق: كتاب بدء المهمة", f"{timezone.localtime(row.at):%Y/%m/%d %H:%M}"):
                    self.assertIn(text, page)
                self.assertIn(self.deputy.full_name or self.deputy.username, page)
        self.assertContains(self.tab(self.director, prefix="/en"), "Closed item: Engagement start letter")
        button = f'<form method="post" action="{self.request_url(engagement)}">'
        self.assertIn(button, plain)
        after = self.tab_html(self.division_head)
        self.assertNotIn(button, after)
        for user in (self.division_head, self.member_auditor):
            with self.subTest(user=user.username):
                for text in (REASON, "بند مغلق"):
                    self.assertNotIn(text, self.tab_html(user))
                self.assertEqual(engagement_letters(User.objects.get(pk=user.pk), engagement).dismissals, [])

    def test_dismissal_of_a_hidden_letter_leaves_no_trace(self):
        engagement, bare = self.new(**SECRET), self.new(**SECRET)
        self.approved_start(engagement)
        self.mark_cancelled(engagement)
        self.mark_cancelled(bare)
        self.dismiss(engagement, CANCELLATION)
        self.assertEqual(self.tab_html(self.division_head, engagement), self.tab_html(self.division_head, bare))
        self.assertIn("بند مغلق: كتاب إلغاء المهمة", self.tab_html(self.director, engagement))

    def test_upgrade_exception_is_not_an_item_someone_closed(self):
        engagement = self.started()
        GapDismissal.objects.bulk_create([GapDismissal(engagement=engagement, kind=START, reason="استثناء الترقية")])
        self.assertNotIn("بند مغلق", self.tab_html(self.director))


class GapPageTests(GapTestCase):
    def test_list_offers_what_the_server_accepts(self):
        plain, drafted, missing = (self.new() for _ in range(3))
        draft = self.draft(engagement=drafted)
        self.approved_start(missing)
        self.mark_cancelled(missing)
        for user in (self.director, self.deputy, self.division_head):
            with self.subTest(user=user.username):
                page = self.list_page(user)
                for engagement, kind in ((plain, START), (missing, CANCELLATION)):
                    self.assertContains(page, f'form="uas-gap-form" formaction="{self.request_url(engagement, kind)}"')
                    self.assertEqual(self.dismiss_url(engagement, kind) in page.content.decode(), user != self.division_head)
                self.assertNotContains(page, f'action="{self.request_url(drafted)}"')
                self.assertNotContains(page, self.dismiss_url(drafted))
                self.assertContains(page, reverse("correspondence:entry_detail", args=[draft.pk]))
                self.assertContains(page, '<form id="uas-gap-form" method="post"')
                self.assertContains(page, f"{GAPS} (3)")

    def test_empty_list(self):
        self.assertContains(self.list_page(self.director), "لا كتب ناقصة الآن.")
        self.assertContains(self.list_page(self.director, prefix="/en"), "No letters are missing now.")

    def test_dismiss_from_the_page(self):
        for prefix, label in (("", DISMISS), ("/en", "Close the item")):
            engagement = self.new()
            url = prefix + self.dismiss_url(engagement)
            client = self.as_user(self.director)
            self.assertContains(self.list_page(self.director, prefix=prefix), label)
            page = client.get(url)
            self.assertContains(page, label)
            self.assertContains(page, engagement.engagement_number)
            refused = client.post(url, {"reason": " "})
            self.assertEqual(refused.status_code, 200)
            self.assertTrue(refused.context["form"].errors)
            refused = client.post(url, {"reason": f"رقم {TEST_CARD}"})
            self.assertTrue(refused.context["form"].errors)
            self.assertFalse(GapDismissal.objects.filter(engagement=engagement).exists())
            done = client.post(url, {"reason": REASON}, follow=True)
            self.assertRedirects(done, prefix + self.list_url())
            self.assertTrue(self.messages(done))
            self.assertEqual(GapDismissal.objects.get(engagement=engagement).reason, REASON)

    def test_dialog_saves_and_shows_errors_inside(self):
        engagement = self.started()
        client = self.as_user(self.director)
        dialog = {"HTTP_X_UAS_EDITOR": "1"}
        self.assertContains(client.get(self.dismiss_url(engagement), **dialog), "data-editor-content")
        self.assertContains(client.post(self.dismiss_url(engagement), {"reason": ""}, **dialog), "data-editor-content")
        self.assertEqual(client.post(self.dismiss_url(engagement), {"reason": REASON}, **dialog).json(), {"saved": self.list_url()})

    def test_stale_page_gets_a_message(self):
        """بند زال أو صار له مسودة بين عرض الصفحة وإرسالها: رسالة في القائمة لا خطأ ولا نموذج بلا أثر."""
        engagement = self.started()
        client = self.as_user(self.director)
        self.draft(engagement=engagement)
        for method in (client.get, client.post):
            response = method(self.dismiss_url(engagement), {"reason": REASON}, follow=True)
            self.assertRedirects(response, self.list_url())
            self.assertIn("مسودة", self.messages(response))
        self.assertEqual(client.get(self.dismiss_url(engagement, "report")).status_code, 404)
        self.assertFalse(GapDismissal.objects.exists())

    def test_list_is_paged(self):
        for _ in range(26):
            self.new()
        page = self.list_page(self.director)
        self.assertEqual(len(page.context["page_obj"].object_list), 25)
        self.assertContains(page, f"{GAPS} (26)")
        self.assertEqual(len(self.list_page(self.director, page=2).context["page_obj"].object_list), 1)


class UpgradedTestCase(TransactionTestCase):
    def setUp(self):
        call_command("seed_roles")
        seed_letter_templates()
        self.director = make_user("director", "head")
        self.entity = AuditableEntity.objects.create(name_ar="جهة", entity_type="department")

    def engagement(self, status, started=True):
        engagement = Engagement.objects.create(
            engagement_year=2026, sequence=next_sequence(2026), quarter="q4", is_unscheduled=True, commission_ref="تكليف",
            division=Division.CONTROL, title_ar="مهمة", linked_entity=self.entity, engagement_type="technical", audit_method="desk",
            lead_supervisor=self.director,
        )
        return self.move(engagement, status, started)

    def move(self, engagement, status, started=True):
        Engagement.objects.filter(pk=engagement.pk).update(status=status, started_at=timezone.now() if started else None)
        return engagement

    def found(self):
        return {(row.engagement.pk, row.kind) for row in missing_letters(self.director)}


@skipUnless(connection.vendor == "postgresql", "سباق حقيقي باتصالين: PostgreSQL وحده")
class ConcurrencyTests(UpgradedTestCase):
    def test_dismissal_meets_creation_and_another_dismissal(self):
        """قفل المهمة يرتّبهما: يُغلق البند أو يُنشأ كتابه، لا كلاهما."""
        def create():
            request_letter(engagement.pk, START, actor=self.director, ip=IP)

        def dismiss():
            dismiss_gap(engagement.pk, START, REASON, actor=self.director, ip=IP)

        for other in (create, dismiss):
            for _ in range(3):
                engagement = self.engagement("in_progress")
                with self.subTest(other.__name__):
                    self.assertCountEqual(race(dismiss, other), ["ok", "refused"])
                    done = GapDismissal.objects.filter(engagement=engagement).count() + Entry.objects.filter(engagement=engagement).count()
                    self.assertEqual(done, 1)


class MigrationTests(UpgradedTestCase):
    """0006 على قاعدة فيها مهام سبقت الميزة، ورجوعها."""

    def setUp(self):
        self.addCleanup(self.migrate_to_latest)
        super().setUp()

    def migrate(self, name):
        MigrationExecutor(connection).migrate([("correspondence", name)])

    def migrate_to_latest(self):
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    def test_upgrade_with_planned_running_completed_and_cancelled(self):
        self.migrate("0005_composed_letters")
        planned = self.engagement("planned", started=False)
        running, reporting = self.engagement("in_progress"), self.engagement("reporting")
        completed, cancelled = self.engagement("completed"), self.engagement("cancelled")
        self.migrate_to_latest()
        row = GapDismissal.objects.get(kind=START)  # وما يستثنيه 0010 في tests/test_correspondence_end_letters.py
        self.assertEqual((row.engagement_id, row.by), (completed.pk, None))
        self.assertTrue(row.reason)
        self.assertEqual(self.found(), {(running.pk, START), (reporting.pk, START)})
        for refused in (completed, cancelled, planned):
            with self.assertRaisesMessage(ValidationError, REFUSAL):
                request_letter(refused.pk, START, actor=self.director, ip=IP)
        # ما كان جارياً يبقى ناقصاً ولو اكتمل بعد الترقية، حتى يُنشأ كتابه
        self.move(running, "completed")
        self.move(planned, "in_progress")
        self.assertEqual(self.found(), {(running.pk, START), (reporting.pk, START), (planned.pk, START)})
        request_letter(running.pk, START, actor=self.director, ip=IP)
        # وما أُلغي بعدها بلا كتاب بدء مرقّم لا يلزمه شيء
        self.move(reporting, "cancelled")
        self.assertEqual(self.found(), {(running.pk, START), (planned.pk, START)})

    def test_goes_back_and_forth_before_use_only(self):
        completed = self.engagement("completed")
        self.migrate("0005_composed_letters")
        self.assertNotIn("correspondence_gapdismissal", connection.introspection.table_names())
        self.migrate("0006_letter_gaps")
        self.assertEqual(GapDismissal.objects.get().engagement_id, completed.pk)

    def test_reverse_checks_every_blocker_before_changing_anything(self):
        """0006 أول ما يُرجع من مرحلته، فيفحص ما يمنع رجوع 0005 و0004 أيضاً، وإلا وقف الرجوع في منتصفه."""
        running = self.engagement("in_progress")

        def composed():
            entry = create_start_draft(running.pk, actor=self.director, ip=IP)
            Entry.objects.filter(pk=entry.pk).update(defers_commission_ref=False)  # مسودة سبقت 0009، وإلا رفضت هي أولاً

        def template():
            template_versions.start_draft(LetterTemplate.objects.first().pk, actor=self.director, ip=IP)

        def dismissal():
            dismiss_gap(running.pk, START, REASON, actor=self.director, ip=IP)

        for blocker, code in ((composed, "0005"), (template, "0004"), (dismissal, "0006")):
            with self.subTest(blocker.__name__):
                Entry.objects.filter(pk__in=Entry.objects.values("pk")).update(is_deleted=True)
                blocker()
                with self.assertRaisesRegex(RuntimeError, code):
                    self.migrate("0003_register_protection")
                self.assertIn("correspondence_gapdismissal", connection.introspection.table_names())
                self.migrate_to_latest()  # 0007 بلا إحالات فرجعت، والنماذج الحالية تقرأ عمودها
                self.clear()

    def clear(self):
        """يزيل المانع بـSQL كما لو لم يكن."""
        with connection.cursor() as cursor:
            if connection.vendor == "postgresql":
                cursor.execute("SET session_replication_role = replica")
            for statement in (
                "DELETE FROM correspondence_entryparticipant",
                "DELETE FROM correspondence_entry",
                "DELETE FROM correspondence_gapdismissal",
                "DELETE FROM correspondence_templateeditor",
                "DELETE FROM correspondence_templateversion WHERE created_by_id IS NOT NULL",
            ):
                cursor.execute(statement)
            if connection.vendor == "postgresql":
                cursor.execute("SET session_replication_role = DEFAULT")
