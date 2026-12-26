"""كتاب بدء المهمة وتبويب «المراسلات» في صفحتها (docs/specs/correspondence.md §5.2 و§6.1 و§6.4 و§7.4)."""
import json
import re
from unittest import mock, skipUnless

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import connection
from django.http import Http404
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Division, User
from apps.correspondence import outgoing, template_versions, templating
from apps.correspondence.engagement_letters import create_start_draft, engagement_letters, letter_needed, request_letter
from apps.correspondence.models import (
    Classification,
    Entry,
    Issuer,
    Kind,
    Purpose,
    Status,
    TemplateKey,
    TemplateStatus,
    TemplateVersion,
)
from apps.engagements.models import Engagement, EngagementStatus, IndependenceDeclaration, ProgramStatus, WorkProgram, next_sequence
from apps.notifications.models import Notification
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.universe.models import AuditableEntity
from tests.base import assert_rows_locked_before_first_event, make_user, race, seed_letter_templates
from tests.test_correspondence_composed import ComposedPageTestCase
from tests.test_correspondence_files import TEST_CARD
from tests.test_correspondence_outgoing import IP, STALE

REFUSAL = "لا يلزم إنشاء كتاب لهذه المهمة الآن."
WARNING = "تعذر إنشاء مسودة كتاب البدء"
CREATE_LABEL = "إنشاء مسودة كتاب البدء"
EMPTY = "لا كتب تظهر لك في هذه المهمة."
CANCELLATION = Purpose.CANCELLATION.value


def active_version(key):
    return TemplateVersion.objects.get(template__key=key, status=TemplateStatus.ACTIVE)


class EngagementLetterTestCase(ComposedPageTestCase):
    def started(self, engagement=None, **fields):
        """مهمة بدأت بلا المرور بالصفحة، كالمهام التي سبقت الميزة."""
        engagement = engagement or self.engagement
        Engagement.objects.filter(pk=engagement.pk).update(
            **{"status": EngagementStatus.IN_PROGRESS, "started_at": timezone.now(), **fields}
        )
        return Engagement.objects.get(pk=engagement.pk)

    def scheduled(self, **extra):
        plan = AnnualPlan.objects.create(year=2025, title_ar="خطة", created_by=self.director)
        item = PlanItem.objects.create(
            annual_plan=plan, sequence=1, activity_name="بند", quarter="q4", linked_entity=self.entity, audit_type="technical",
            audit_method="desk", mandatory_reference=MandatoryReference.objects.first(), planned_hours=10,
            created_by=self.director, updated_by=self.director,
        )
        return self.make_engagement(Division.IT_PAYMENT_SYSTEMS, is_unscheduled=False, commission_ref="", plan_item=item, **extra)

    def start(self, user=None, engagement=None, prefix=""):
        """«بدء التنفيذ» من الصفحة، بعد اعتماد البرنامج وإقرارات الفريق."""
        engagement = engagement or self.engagement
        if not engagement.members.exists():
            self.add_member(engagement, self.member_auditor)
        if not WorkProgram.objects.filter(engagement=engagement).exists():
            program = WorkProgram.objects.create(engagement=engagement, created_by=self.division_head)
            program.status, program.approved_by, program.approved_at = ProgramStatus.APPROVED, self.director, timezone.now()
            program.save()
            for member in engagement.members.all():
                IndependenceDeclaration.objects.create(
                    engagement=engagement, member=member, declaration_text="إقرار", no_conflict_confirmed=True, declared_by=member.user
                )
        return self.engagement_post(user or self.director, "engagement_start", engagement, prefix=prefix)

    def engagement_post(self, user, name, engagement, data=None, prefix=""):
        url = prefix + reverse(f"engagements:{name}", args=[engagement.pk])
        return self.as_user(user).post(url, data or {}, follow=True)

    def draft(self, actor=None, engagement=None):
        return create_start_draft((engagement or self.started()).pk, actor=actor or self.director, ip=IP)

    def request(self, user=None, engagement=None, kind="start"):
        user = User.objects.get(pk=(user or self.division_head).pk)
        return request_letter((engagement or self.engagement).pk, kind, actor=user, ip=IP)

    def refill(self, entry, actor=None, seen=None):
        actor = User.objects.get(pk=(actor or self.member_auditor).pk)
        return outgoing.refill(entry.pk, seen_fingerprint=self.seen(entry) if seen is None else seen, actor=actor, ip=IP)

    def tab(self, user, engagement=None, prefix=""):
        url = prefix + reverse("engagements:engagement_detail", args=[(engagement or self.engagement).pk])
        response = self.as_user(user).get(url, {"tab": "letters"})
        self.assertEqual(response.status_code, 200)
        return response

    def tab_html(self, user, engagement=None):
        """متن التبويب وحده."""
        html = self.tab(user, engagement).content.decode()
        self.assertIn('id="letters"', html)
        return re.sub(r'value="\w{64}"', "", html.split('class="uas-detail__main"')[1].split("</aside>")[0])

    def request_url(self, engagement=None, kind="start"):
        return reverse("correspondence:letter_request", args=[(engagement or self.engagement).pk, kind])

    def activate_new_version(self, key=TemplateKey.START_UNSCHEDULED, **texts):
        old, who = active_version(key), {"actor": self.director, "ip": IP}
        version = template_versions.start_draft(old.template_id, **who)

        def seen():
            version.refresh_from_db()
            return {"seen_fingerprint": template_versions.content_fingerprint(version)}

        if texts:
            template_versions.edit_draft(version.pk, {**template_versions.texts_of(version), **texts}, **seen(), **who)
        template_versions.preview(version.pk, **who)
        template_versions.activate(version.pk, **seen(), actor=self.deputy, ip=IP)
        version.refresh_from_db()
        return version

    def letters(self, engagement=None):
        return Entry.objects.filter(engagement=engagement or self.engagement)


class StartDraftTests(EngagementLetterTestCase):
    def assertText(self, entry, key, values):
        version = active_version(key)
        self.assertEqual(entry.template_version, version)
        for field in ("addressee", "subject", "body"):
            self.assertEqual(getattr(entry, field), templating.fill(getattr(version, field), values), field)

    def test_scheduled_and_unscheduled_text(self):
        scheduled, unscheduled = self.started(self.scheduled()), self.started()
        first, second = self.draft(engagement=scheduled), self.draft(engagement=unscheduled)
        self.assertText(first, TemplateKey.START_SCHEDULED, templating.engagement_values(scheduled))
        self.assertText(second, TemplateKey.START_UNSCHEDULED, templating.engagement_values(unscheduled))
        self.assertIn(f"({scheduled.sequence}/4/26)", first.body)
        self.assertIn("2025", first.body)
        self.assertIn(f"({unscheduled.sequence}/4/26)", second.body)
        self.assertIn("(تكليف)", second.body)
        for entry in (first, second):
            self.assertNotIn("{", entry.addressee + entry.subject + entry.body)
            self.assertEqual(
                (entry.kind, entry.status, entry.issuer, entry.signatory, entry.created_by, entry.purpose),
                (Kind.START, Status.DRAFT, Issuer.DIRECTOR, self.director, self.director, ""),
            )
            self.assertEqual(self.participants(entry), set())

    def test_classification_and_circulation_come_from_the_engagement(self):
        engagement = self.started(classification=Classification.TOP_SECRET, circulation_scope="internal")
        entry = self.draft(engagement=engagement)
        self.assertEqual((entry.classification, entry.circulation_scope), ("top_secret", "internal"))

    def test_values_are_printed_as_they_are(self):
        """قيمة فيها `{` أو `<` أو رقم لاتيني تُطبع كما هي ولا تُستبدل ثانية."""
        AuditableEntity.objects.filter(pk=self.entity.pk).update(name_ar="قسم {رقم_المهمة} <b>7</b>")
        entry = self.draft(engagement=self.started(commission_ref="{اسم_الجهة} A-12"))
        self.assertIn("قسم {رقم_المهمة} <b>7</b>", entry.addressee)
        self.assertIn("({اسم_الجهة} A-12)", entry.body)
        page = self.page(self.director, entry)
        self.assertContains(page, "&lt;b&gt;7&lt;/b&gt;")
        self.assertNotContains(page, "<b>7</b>")

    def test_letter_is_arabic_from_the_english_interface(self):
        self.start(prefix="/en")
        entry = self.letters().get()
        self.assertText(entry, TemplateKey.START_UNSCHEDULED, templating.engagement_values(self.engagement))

    def test_creation_is_recorded_without_text_and_notifies_nobody(self):
        entry = self.draft()
        detail = self.events("outgoing_created").get().detail
        expected = {"kind": "start", "purpose": "", "template_version": str(entry.template_version_id), "by_system": True}
        self.assertEqual({key: detail[key] for key in expected}, expected)
        self.assertNotIn(entry.addressee, json.dumps(detail, ensure_ascii=False))
        self.assertFalse(Notification.objects.exists())

    def test_reopen_creates_nothing(self):
        self.start()
        entry = self.letters().get()
        self.call("delete_draft", entry, actor=self.director)
        self.engagement_post(self.director, "engagement_under_review", self.engagement)
        response = self.engagement_post(self.director, "engagement_reopen", self.engagement, {"reason": "استكمال"})
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.status, EngagementStatus.IN_PROGRESS)
        self.assertEqual(list(self.letters()), [entry])
        self.assertNotIn("كتاب البدء", self.messages(response))

    def test_repeat_creates_nothing(self):
        entry = self.draft()
        before = self.events("outgoing_created").count()
        self.assertIsNone(self.draft(engagement=self.engagement))
        self.assertEqual((self.letters().get(), self.events("outgoing_created").count()), (entry, before))

    def test_not_created_for_an_engagement_that_does_not_need_it(self):
        for name, engagement in (
            ("planned", self.make_engagement(Division.CONTROL)),
            ("cancelled", self.started(self.make_engagement(Division.CONTROL), status=EngagementStatus.CANCELLED, cancelled_reason="س")),
            ("deleted", self.started(self.make_engagement(Division.CONTROL), is_deleted=True)),
        ):
            with self.subTest(name):
                self.assertIsNone(self.draft(engagement=engagement))
        self.assertFalse(Entry.objects.exists())

    def test_cancelled_or_deleted_letter_can_be_replaced(self):
        entry = self.draft()
        self.call("delete_draft", entry, actor=self.director)
        second = self.draft(engagement=self.engagement)
        self.call("cancel", self.approve(self.submitted(second)), "لم يخرج", actor=self.director)
        self.assertIsNotNone(self.draft(engagement=self.engagement))

    def test_no_director_leaves_visible_problem(self):
        User.objects.filter(pk=self.director.pk).update(head_title="")
        entry = self.draft(self.deputy)
        self.assertIsNone(entry.signatory)
        self.assertRefused(self.call, "submit", entry, actor=self.member_auditor)
        page = self.page(self.member_auditor, entry)
        self.assertContains(page, "لا يوجد حساب فعّال يوقّع باسم هذا المُصدِر")
        self.assertFalse(page.context["can"]["submit"])

    def test_two_directors_leave_the_choice_to_the_preparer(self):
        make_user("director2", "head")
        entry = self.draft()
        self.assertIsNone(entry.signatory)
        self.assertContains(self.page(self.member_auditor, entry), "لم يُختر موقّع")

    def test_template_that_prints_nothing_shows_the_reason_on_the_draft(self):
        for field, reason in (("addressee", "اكتب الجهة"), ("subject", "اكتب موضوع الكتاب")):
            with self.subTest(field):
                engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                self.activate_new_version(**{"addressee": "{المخاطَب}", "subject": "بدء مهمة", field: "\u200b"})
                entry = self.draft(engagement=engagement)
                self.assertContains(self.page(self.director, entry), reason)
                self.assertRefused(self.call, "submit", entry, actor=self.director)

    def test_director_who_started_approves_directly(self):
        self.start(self.director)
        entry = self.letters().get()
        self.assertEqual((entry.created_by, self.participants(entry)), (self.director, set()))
        entry = self.approve(self.call("submit", entry, actor=self.director))
        self.assertEqual((entry.status, entry.approved_by), (Status.APPROVED, self.director))

    def test_audit_failure_creates_nothing(self):
        engagement = self.started()
        with mock.patch("apps.correspondence.common.auditlog.record", side_effect=RuntimeError("audit down")):
            self.assertRefused(create_start_draft, engagement.pk, actor=self.director, ip=IP, error=RuntimeError)


class StartPageTests(EngagementLetterTestCase):
    def assertStarted(self, response):
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.status, EngagementStatus.IN_PROGRESS)
        self.assertRedirects(response, reverse("engagements:engagement_detail", args=[self.engagement.pk]))

    def assertStartedWithWarning(self, response):
        self.assertStarted(response)
        self.assertEqual([message.level_tag for message in response.context["messages"]], ["warning"])
        self.assertContains(response, WARNING)
        self.assertFalse(Entry.objects.exists())
        self.assertFalse(self.events("outgoing_created").exists())
        self.assertTrue(self.events("engagement_status_changed").exists())

    def test_success_message_links_to_the_draft(self):
        for prefix, label in (("", "افتح مسودة كتاب البدء"), ("/en", "Open the start letter draft")):
            with self.subTest(prefix=prefix):
                engagement = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
                response = self.start(self.division_head, engagement, prefix=prefix)
                link = prefix + reverse("correspondence:entry_detail", args=[self.letters(engagement).get().pk])
                self.assertContains(response, f'<a class="linklike" href="{link}">{label}</a>', html=True)
                self.assertEqual(self.letters(engagement).get().created_by, self.division_head)

    def test_refused_start_creates_nothing(self):
        self.engagement_post(self.director, "engagement_start", self.engagement)
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.status, EngagementStatus.PLANNED)
        self.assertFalse(Entry.objects.exists())

    def test_broken_template_does_not_stop_start(self):
        """حقل بلا قيمة (`KeyError`) لا يخرج من البدء؛ وبعد إصلاحه ينشئ الزر الكتاب."""
        with mock.patch.object(outgoing, "engagement_values", return_value={}):
            with self.assertLogs("apps.engagements.views", "ERROR"):
                self.assertStartedWithWarning(self.start(self.division_head))
            self.assertContains(self.tab(self.division_head), CREATE_LABEL)
            refused = self.as_user(self.division_head).post(self.request_url(), follow=True)
            self.assertEqual(refused.status_code, 200)
            self.assertIn("القالب", self.messages(refused))
            self.assertFalse(Entry.objects.exists())
        self.assertButtonCreates()

    def test_any_error_does_not_stop_start(self):
        failures = {
            "audit": mock.patch("apps.correspondence.common.auditlog.record", side_effect=RuntimeError("audit down")),
            "database": mock.patch.object(outgoing, "_record_created", side_effect=self.break_the_transaction),
        }
        for name, failure in failures.items():
            with self.subTest(name):
                self.engagement = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
                with failure, self.assertLogs("apps.engagements.views", "ERROR"):
                    self.assertStartedWithWarning(self.start(self.division_head))
        self.assertButtonCreates()

    @staticmethod
    def break_the_transaction(*args, **kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM no_such_table")

    def test_card_number_in_the_engagement_does_not_stop_start(self):
        Engagement.objects.filter(pk=self.engagement.pk).update(commission_ref=f"تكليف {TEST_CARD}")
        with self.assertLogs("apps.engagements.views", "ERROR") as logged:
            self.assertStartedWithWarning(self.start(self.division_head))
        self.assertNotIn(TEST_CARD, "".join(logged.output))

    def assertButtonCreates(self):
        response = self.as_user(self.division_head).post(self.request_url(), follow=True)
        entry = self.letters().get()
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertEqual((entry.kind, entry.created_by, self.participants(entry)), (Kind.START, self.division_head, set()))
        self.assertIs(self.events("outgoing_created").get().detail["by_system"], False)
        self.assertNotContains(self.tab(self.division_head), CREATE_LABEL)


class RequestTests(EngagementLetterTestCase):
    def assertGeneric(self, *args, **kwargs):
        self.assertEqual(self.assertRefused(self.request, *args, **kwargs).messages, [REFUSAL])

    def test_every_refusal_is_the_one_general_message(self):
        cancelled = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
        self.started(cancelled, status=EngagementStatus.CANCELLED, cancelled_reason="س")
        with self.subTest("planned"):
            self.assertGeneric()
        with self.subTest("cancelled"):
            self.assertGeneric(engagement=cancelled)
        self.draft()
        with self.subTest("exists"):
            self.assertGeneric()

    def test_hidden_letter_gives_generic_refusal(self):
        engagement = self.started(classification=Classification.TOP_SECRET)
        entry = self.draft(engagement=engagement)
        for user in (self.division_head, self.member_auditor):
            with self.subTest(user=user.username):
                self.assertFalse(outgoing.visible_entries(user).filter(pk=entry.pk).exists())
                self.assertGeneric(user)
                response = self.as_user(user).post(self.request_url(), follow=True)
                self.assertRedirects(response, reverse("engagements:engagement_detail", args=[engagement.pk]) + "?tab=letters")
                self.assertEqual(self.messages(response), REFUSAL)
        self.assertEqual(self.letters().get(), entry)

    def test_hidden_start_letter_blocks_manual_cancellation_letter(self):
        """وإلا أخذ مُنشئ المسودة منها عدد كتاب محجوب ومخاطَبه."""
        start = self.approve(self.submitted(self.draft(engagement=self.started(classification=Classification.TOP_SECRET)), self.director))
        self.started(status=EngagementStatus.CANCELLED, cancelled_reason="سبب")
        engagement = Engagement.objects.get(pk=self.engagement.pk)
        for user in (self.division_head, self.member_auditor):
            with self.subTest(user=user.username):
                self.assertTrue(outgoing.visible_entries(self.director).filter(pk=start.pk).exists())
                self.assertFalse(letter_needed(user, engagement, CANCELLATION))
                self.assertGeneric(user, kind=CANCELLATION)
                self.assertNotContains(self.tab(user), self.request_url(kind=CANCELLATION))
        self.assertTrue(letter_needed(self.director, engagement, CANCELLATION))
        self.assertEqual(self.letters().get(), start)

    def test_cancellation_letter_needs_a_numbered_start_letter_and_a_cancelled_engagement(self):
        self.draft()
        self.assertFalse(letter_needed(self.director, self.started(), CANCELLATION))
        cancelled = self.started(status=EngagementStatus.CANCELLED, cancelled_reason="سبب")
        self.assertFalse(letter_needed(self.director, cancelled, CANCELLATION))
        self.assertGeneric(self.director, kind=CANCELLATION)

    def test_needs_permission_and_scope(self):
        self.started()
        self.assertRefused(self.request, self.viewer, error=PermissionDenied)
        for user in (self.other_head, self.other_auditor):
            with self.subTest(user=user.username):
                self.assertRefused(self.request, user, error=Http404)
        self.assertRefused(self.request, kind="report", error=Http404)

    def test_get_and_post_out_of_scope_404(self):
        entry = self.draft()
        for user in (self.other_head, self.other_auditor):
            with self.subTest(user=user.username):
                self.assertEqual(self.as_user(user).post(self.request_url()).status_code, 404)
                self.assertEqual(self.get(user, "entry_detail", entry.pk).status_code, 404)
                self.assertEqual(self.post(user, "letter_refill", entry.pk).status_code, 404)
        self.assertEqual(self.as_user(self.director).get(self.request_url()).status_code, 405)
        self.assertEqual(self.as_user(self.director).post(self.request_url(kind="report")).status_code, 404)
        for user in (self.viewer, self.sysadmin, self.auditee):
            with self.subTest(user=user.username):
                self.assertEqual(self.as_user(user).post(self.request_url()).status_code, 403)


class StateGateTests(EngagementLetterTestCase):
    """كتاب البدء لا يُقدَّم ولا يُعتمد إلا لمهمة بدأت وما زالت قائمة."""

    states = {
        "planned": {"status": EngagementStatus.PLANNED, "started_at": None},
        "cancelled": {"status": EngagementStatus.CANCELLED, "cancelled_reason": "سبب"},
        "deleted": {"is_deleted": True},
    }

    def test_submit_and_approve_refused_unless_the_engagement_runs(self):
        for name, fields in self.states.items():
            engagement = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
            draft = self.draft(engagement=self.started(engagement))
            self.started(engagement, **fields)
            with self.subTest(name, step="submit"):
                self.assertRefused(self.call, "submit", draft, actor=self.director)
                page = self.page(self.director, draft)
                self.assertFalse(page.context["can"]["submit"])
                self.assertContains(page, str(outgoing.submit_problem(self.fresh(draft))))
            self.started(engagement, is_deleted=False)
            pending = self.call("submit", draft, actor=self.director)
            self.started(engagement, **fields)
            with self.subTest(name, step="approve"):
                self.assertRefused(self.approve, pending)
                self.assertFalse(self.page(self.director, pending).context["can"]["approve"])


class RefillTests(EngagementLetterTestCase):
    def test_existing_draft_keeps_its_version_until_refill(self):
        entry = self.draft()
        old, text = entry.template_version, entry.subject
        new = self.activate_new_version(subject="موضوع جديد.")
        self.assertEqual((self.fresh(entry).template_version, self.fresh(entry).subject), (old, text))
        entry = self.fresh(self.refill(entry))
        self.assertEqual((entry.template_version, entry.subject, entry.status), (new, "موضوع جديد.", Status.DRAFT))

    def test_refill_makes_participant(self):
        self.start(self.director)
        entry = self.letters().get()
        self.activate_new_version(subject="موضوع جديد.")
        self.refill(entry, self.director)
        self.assertEqual(self.participants(entry), {self.director})
        self.assertIn("reviewer", self.assertRefused(self.call, "submit", entry, actor=self.director).error_dict)

    def test_refill_restores_the_text_and_records_field_names_only(self):
        entry = self.draft()
        self.update(entry, self.member_auditor, body="نص كتبه المُعدّ.")
        before = self.events("outgoing_updated").count()
        self.refill(entry)
        self.assertEqual(self.events("outgoing_updated").count(), before + 1)
        detail = self.events("outgoing_updated").order_by("created_at").last().detail
        self.assertEqual(detail["changed_fields"], ["body"])
        self.assertNotIn("نص كتبه", json.dumps(detail, ensure_ascii=False))
        self.assertNotIn("تكليف", json.dumps(detail, ensure_ascii=False))
        self.assertIn("(تكليف)", self.fresh(entry).body)

    def test_refused_where_the_button_is_hidden(self):
        entry = self.draft()
        self.activate_new_version(subject="موضوع جديد.")
        with self.subTest("stale"):
            self.assertIn(STALE, str(self.assertRefused(self.refill, entry, seen="0" * 64)))
        with self.subTest("out of scope"):
            self.assertRefused(self.refill, entry, self.other_head, error=Http404)
        with self.subTest("general letter"):
            self.assertRefused(self.refill, self.create(self.member_auditor, engagement=self.engagement), error=Http404)
        with self.subTest("pending"):
            self.submitted(entry)
            self.assertRefused(self.refill, entry)
        with self.subTest("unchanged"):
            other = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
            self.assertRefused(self.refill, self.draft(engagement=other), self.director)

    def test_audit_failure_keeps_the_text(self):
        entry = self.draft()
        self.activate_new_version(subject="موضوع جديد.")
        with mock.patch("apps.correspondence.common.auditlog.record", side_effect=RuntimeError("audit down")):
            self.assertRefused(self.refill, entry, error=RuntimeError)
        self.assertEqual(self.participants(entry), set())

    def test_page_offers_it_with_a_confirmation(self):
        entry = self.draft()
        url = reverse("correspondence:letter_refill", args=[entry.pk])
        self.assertNotContains(self.page(self.member_auditor, entry), url)
        self.activate_new_version(subject="موضوع جديد.")
        page = self.page(self.member_auditor, entry)
        self.assertContains(page, "أعد الملء من القالب الحالي")
        self.assertRegex(page.content.decode(), rf'action="{url}" data-confirm="[^"]+؟')
        seen = {"seen_fingerprint": self.fingerprint(self.member_auditor, entry)}
        response = self.post(self.member_auditor, "letter_refill", entry.pk, data=seen, follow=True)
        self.assertRedirects(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertContains(response, "موضوع جديد.")


class TabTests(EngagementLetterTestCase):
    def test_tab_lists_the_letters_of_the_engagement(self):
        entry = self.draft()
        incoming = self.incoming(engagement=self.engagement, subject="وارد المهمة")
        self.incoming(subject="وارد آخر")
        response = self.tab(self.member_auditor)
        self.assertContains(response, reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertContains(response, incoming.subject)
        self.assertNotContains(response, "وارد آخر")
        self.assertNotContains(response, CREATE_LABEL)
        self.assertNotContains(response, EMPTY)

    def test_button_is_shown_where_the_server_accepts_it(self):
        self.started()
        for user in (self.director, self.deputy, self.division_head, self.member_auditor, self.other_head, self.other_auditor):
            with self.subTest(user=user.username):
                shown = self.request_url() in self.tab_html(user)
                self.assertEqual(shown, user not in (self.other_head, self.other_auditor))
                self.assertEqual(shown, engagement_letters(user, self.engagement_now()).can_create_start)
        self.assertNotContains(self.tab(self.director, self.make_engagement(Division.CONTROL)), CREATE_LABEL)

    def engagement_now(self):
        return Engagement.objects.get(pk=self.engagement.pk)

    def test_tab_shows_no_trace_of_hidden_letter(self):
        """متن التبويب هو نفسه لمهمة لا كتاب لها ولا يلزمها، ولمهمة كتابها محجوب."""
        for user in (self.division_head, self.member_auditor):
            with self.subTest(user=user.username):
                bare = self.make_engagement(Division.IT_PAYMENT_SYSTEMS)
                hiding = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS), classification=Classification.TOP_SECRET)
                for engagement in (bare, hiding):
                    self.add_member(engagement, self.member_auditor)
                entry = self.draft(engagement=hiding)
                self.assertNotIn(str(entry.pk), self.tab(user, hiding).content.decode())
                self.assertEqual(self.tab_html(user, hiding), self.tab_html(user, bare))
                self.assertIn(EMPTY, self.tab_html(user, hiding))

    def test_tab_absent_for_viewer(self):
        self.draft()
        self.assertIsNone(engagement_letters(self.viewer, self.engagement))
        response = self.tab(self.viewer)
        self.assertNotIn("letters", [tab["key"] for tab in response.context["tabs"]])
        self.assertNotContains(response, 'id="letters"')
        self.assertEqual(response.context["active_tab"], "overview")

    def test_english_tab(self):
        self.started()
        response = self.tab(self.division_head, prefix="/en")
        self.assertContains(response, "Correspondence")
        self.assertContains(response, "Create the start letter draft")

    def test_query_count_does_not_grow_with_the_letters(self):
        def queries():
            with CaptureQueriesContext(connection) as captured:
                tab = engagement_letters(User.objects.get(pk=self.member_auditor.pk), self.engagement)
                [(row.party_display, row.is_awaiting) for row in tab.rows]
            return len(captured)

        self.incoming(engagement=self.engagement)
        one = queries()
        for _ in range(4):
            self.incoming(engagement=self.engagement, party_type="internal", party_entity=self.entity)
        self.assertEqual(queries(), one)


@skipUnlessDBFeature("has_select_for_update")
class LockOrderTests(EngagementLetterTestCase):
    def test_rows_are_locked_before_the_first_event_and_the_engagement_first(self):
        self.started()
        entry = []
        actions = {
            "create": lambda: entry.append(self.draft(engagement=self.engagement)),
            "refill": lambda: self.refill(entry[0]),
            "request": lambda: self.request(),
        }
        for name, action in actions.items():
            if name == "refill":
                self.activate_new_version(subject="موضوع جديد.")
            if name == "request":
                self.call("delete_draft", entry[0], actor=self.director)
            with self.subTest(name), CaptureQueriesContext(connection) as captured:
                action()
            assert_rows_locked_before_first_event(self, captured)
            first = next(q["sql"] for q in captured.captured_queries if " FOR UPDATE" in q["sql"])
            self.assertIn('FROM "engagements_engagement"', first)


@skipUnless(connection.vendor == "postgresql", "سباق حقيقي باتصالين: PostgreSQL وحده")
class ConcurrencyTests(TransactionTestCase):
    def setUp(self):
        call_command("seed_roles")
        seed_letter_templates()
        self.director = make_user("director", "head")
        self.deputy = make_user("deputy", "head", head_title="deputy")
        entity = AuditableEntity.objects.create(name_ar="جهة", entity_type="department")
        self.engagement = Engagement.objects.create(
            engagement_year=2026, sequence=next_sequence(2026), quarter="q4", is_unscheduled=True, commission_ref="تكليف",
            division=Division.CONTROL, title_ar="مهمة", linked_entity=entity, engagement_type="technical", audit_method="desk",
            lead_supervisor=self.director,
        )
        Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.IN_PROGRESS, started_at=timezone.now())

    def test_two_simultaneous_creations_give_one_letter(self):
        def automatic():
            if create_start_draft(self.engagement.pk, actor=self.director, ip=IP) is None:
                raise ValidationError("موجود")

        def by_button():
            request_letter(self.engagement.pk, "start", actor=self.deputy, ip=IP)

        for actions in ((automatic, automatic), (automatic, by_button), (by_button, by_button)):
            with self.subTest([action.__name__ for action in actions]):
                self.assertCountEqual(race(*actions), ["ok", "refused"])
                Entry.objects.get(is_deleted=False)
                Entry.objects.update(is_deleted=True)
