"""كتاب بدء المهمة وتبويب «المراسلات» في صفحتها (docs/specs/correspondence.md §5.2 و§6.1 و§6.4 و§7.4)."""
import json
import re
import shutil
import tempfile
from unittest import mock, skipUnless

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import connection, transaction
from django.http import Http404
from django.test import TransactionTestCase, override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Division, User
from apps.auditlog.models import AuditEvent
from apps.correspondence import entries, files, outgoing, template_versions, templating
from apps.correspondence.engagement_letters import (
    CancelOutcome,
    cancellation_to_complete,
    create_start_draft,
    engagement_cancelled,
    engagement_letters,
    letter_needed,
    request_letter,
)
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
from tests.base import assert_rows_locked_before_first_event, make_user, open_register, race, seed_letter_templates
from tests.test_correspondence_composed import PDF, RENDER, ComposedPageTestCase
from tests.test_correspondence_files import TEST_CARD
from tests.test_correspondence_outgoing import IP, STALE, seen_now
from tests.test_correspondence_views import PageMixin

REFUSAL = "لا يلزم إنشاء كتاب لهذه المهمة الآن."
WARNING = "تعذر إنشاء مسودة كتاب البدء"
CREATE_LABEL = "إنشاء مسودة كتاب البدء"
EMPTY = "لا كتب تظهر لك في هذه المهمة."
CANCELLATION = Purpose.CANCELLATION.value
CANCEL_REASON = "تضارب أولويات داخلي"
CANCEL_WARNING = "تعذرت معالجة كتاب بدئها"
NOTICE = "لم يُعتمد كتاب إلغاء هذه المهمة بعد"
LEFTOVER = "بقي كتاب بدئها بلا حذف"
CREATE_CANCELLATION = "إنشاء كتاب إلغاء"
RETRY = "أعد المحاولة"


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

    def cancel_engagement(self, engagement=None, user=None, prefix=""):
        """«إلغاء المهمة» من الصفحة، بسبب داخلي."""
        data = {"cancelled_reason": CANCEL_REASON}
        return self.engagement_post(user or self.director, "engagement_cancel", engagement or self.engagement, data, prefix)

    def mark_cancelled(self, engagement=None):
        """المهمة ملغاة وكتبها لم تُعالج، كما بعد فشل المعالجة."""
        return self.started(engagement, status=EngagementStatus.CANCELLED, cancelled_reason=CANCEL_REASON)

    def handle(self, engagement=None, actor=None):
        actor = User.objects.get(pk=(actor or self.director).pk)
        return engagement_cancelled((engagement or self.engagement).pk, actor=actor, ip=IP)

    def approved_start(self, engagement=None):
        return self.approve(self.submitted(self.draft(engagement=engagement or self.started()), self.director))

    def cancellation_letter(self, engagement=None):
        return self.letters(engagement).get(purpose=CANCELLATION, is_deleted=False)

    def cancelled_with_letter(self, engagement=None):
        """(كتاب البدء المرقّم، مسودة كتاب الإلغاء) لمهمة أُلغيت."""
        start = self.approved_start(engagement)
        self.mark_cancelled(engagement)
        self.assertEqual(self.handle(engagement), CancelOutcome.LETTER_DRAFTED)
        return start, self.cancellation_letter(engagement)

    def retry_url(self, engagement=None):
        return reverse("correspondence:cancellation_retry", args=[(engagement or self.engagement).pk])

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
            self.assertEqual(getattr(entry, f"printed_{field}"), templating.fill(getattr(version, field), values), field)

    def test_scheduled_and_unscheduled_text(self):
        scheduled, unscheduled = self.started(self.scheduled()), self.started()
        first, second = self.draft(engagement=scheduled), self.draft(engagement=unscheduled)
        self.assertText(first, TemplateKey.START_SCHEDULED, templating.engagement_values(scheduled))
        self.assertText(second, TemplateKey.START_UNSCHEDULED, templating.engagement_values(unscheduled))
        self.assertIn(f"({scheduled.sequence}/4/26)", first.body)
        self.assertIn("2025", first.body)
        self.assertIn(f"({unscheduled.sequence}/4/26)", second.body)
        self.assertIn("(تكليف)", second.printed_body)
        for entry in (first, second):
            self.assertNotIn("{", entry.printed_addressee + entry.printed_subject + entry.printed_body)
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
        self.assertIn("قسم {رقم_المهمة} <b>7</b>", entry.printed_addressee)
        self.assertIn("({اسم_الجهة} A-12)", entry.printed_body)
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
                # القالب نفسه يُرفض إن كان فارغاً؛ وحقله قد لا يُطبع منه شيء في مهمة بعينها
                self.activate_new_version(**{"addressee": "{المخاطَب}", "subject": "بدء مهمة", field: "{عنوان_المهمة}"})
                Engagement.objects.filter(pk=engagement.pk).update(title_ar="\u200b")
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

    def test_warning_names_the_button_only_for_who_has_it(self):
        """المشرف الرئيسي من شعبة أخرى يبدأ المهمة وهي خارج نطاقه في السجل، فلا يُدل على زر لا يراه."""
        for user, has_button in ((self.division_head, True), (self.other_head, False)):
            for prefix, tab, other in (("", "من تبويب «المراسلات»", "أبلغ مسؤول الشعبة"), ("/en", "from the Correspondence tab", "Ask the division head")):
                with self.subTest(user=user.username, prefix=prefix):
                    engagement = self.make_engagement(Division.IT_PAYMENT_SYSTEMS, lead_supervisor=self.other_head)
                    with mock.patch.object(outgoing, "engagement_values", return_value={}), self.assertLogs("apps.engagements.views", "ERROR"):
                        text = self.messages(self.start(user, engagement, prefix))
                    self.assertEqual((tab in text, other in text), (has_button, not has_button), text)
                    self.assertEqual(self.request_url(engagement) in self.tab(user, engagement).content.decode(), has_button)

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
        self.assertIn("(تكليف)", self.fresh(entry).printed_body)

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


class CancellationTests(EngagementLetterTestCase):
    """المهمة تُلغى: كتاب بدئها غير المرقّم يُحذف، والمرقّم يُفتح له كتاب إلغاء (§6.3)."""

    def test_draft_deleted_without_number(self):
        for name in ("draft", "pending"):
            with self.subTest(name):
                engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                entry = self.draft(engagement=engagement)
                if name == "pending":
                    self.submitted(entry, self.director)
                before = self.last_number()
                response = self.cancel_engagement(engagement)
                engagement.refresh_from_db()
                self.assertEqual(engagement.status, EngagementStatus.CANCELLED)
                entry = self.fresh(entry)
                self.assertEqual((entry.is_deleted, entry.number, self.last_number()), (True, None, before))
                self.assertEqual(self.letters(engagement).count(), 1)
                event = self.events("outgoing_draft_deleted").get(object_id=str(entry.pk))
                self.assertEqual((event.detail["reason"], event.actor), ("engagement_cancelled", self.director))
                self.assertIn("حُذفت مسودة كتاب البدء", self.messages(response))
                self.assertNotContains(response, NOTICE)

    def test_approved_opens_filled_letter(self):
        for name in ("approved", "issued"):
            with self.subTest(name):
                engagement = self.started(
                    self.make_engagement(Division.IT_PAYMENT_SYSTEMS), classification="restricted", circulation_scope="internal"
                )
                start = self.approved_start(engagement)
                if name == "issued":
                    self.sign(start, self.director)
                Engagement.objects.filter(pk=engagement.pk).update(classification="secret")
                response = self.cancel_engagement(engagement, self.deputy)
                start, entry = self.fresh(start), self.cancellation_letter(engagement)
                self.assertEqual(start.status, name)
                self.assertEqual(
                    entry.body,
                    f"إشارةً إلى كتابنا ذي العدد ({start.reference}) بتاريخ ({start.dated_on:%Y/%m/%d})، نود إعلامكم بإلغاء المهمة "
                    f"التدقيقية ذات الرقم ({engagement.sequence}/4/26).",
                )
                self.assertEqual((entry.subject, entry.addressee), ("إلغاء مهمة تدقيقية.", start.addressee))
                self.assertEqual((entry.classification, entry.circulation_scope), ("restricted", "internal"))
                self.assertEqual(
                    (entry.kind, entry.purpose, entry.status, entry.refers_to, entry.issuer, entry.signatory, entry.created_by),
                    (Kind.GENERAL, CANCELLATION, Status.DRAFT, start, Issuer.DIRECTOR, self.director, self.deputy),
                )
                self.assertEqual((self.participants(entry), entry.template_version), (set(), None))
                detail = self.events("outgoing_created").get(object_id=str(entry.pk)).detail
                expected = {"kind": "general", "purpose": CANCELLATION, "template_version": None, "by_system": True}
                self.assertEqual({key: detail[key] for key in expected}, expected)
                self.assertNotIn(entry.addressee, json.dumps(detail, ensure_ascii=False))
                self.assertIn("أُنشئت مسودة كتاب الإلغاء", self.messages(response))

    def test_letter_is_arabic_from_the_english_interface(self):
        self.approved_start()
        self.cancel_engagement(prefix="/en")
        entry = self.cancellation_letter()
        self.assertEqual(entry.subject, "إلغاء مهمة تدقيقية.")
        self.assertIn("نود إعلامكم بإلغاء", entry.body)

    def test_addressee_is_copied_as_it_is(self):
        """مخاطَب فيه `{` أو `<` يُنقل كما هو."""
        AuditableEntity.objects.filter(pk=self.entity.pk).update(name_ar="قسم {عدد} <b>7</b>")
        start, entry = self.cancelled_with_letter()
        self.assertEqual(entry.printed_addressee, start.addressee)
        self.assertIn("{عدد} <b>7</b>", entry.printed_addressee)
        self.assertIsNone(outgoing.submit_problem(entry))

    def test_never_started_does_nothing(self):
        response = self.cancel_engagement()
        self.engagement.refresh_from_db()
        self.assertEqual(self.engagement.status, EngagementStatus.CANCELLED)
        self.assertFalse(Entry.objects.exists())
        self.assertEqual(self.messages(response), "أُلغيت المهمة بتسجيل السبب.")

    def test_nothing_happens_unless_the_engagement_is_cancelled(self):
        for name, prepare in (("draft", self.draft), ("approved", lambda: self.approve(self.submitted(self.letters().get(), self.director)))):
            prepare()
            with self.subTest(name):
                before = AuditEvent.objects.count()
                self.assertEqual(self.handle(), CancelOutcome.NOTHING)
                self.assertEqual((self.letters().get().is_deleted, AuditEvent.objects.count()), (False, before))

    def test_cancelled_start_letter_opens_nothing(self):
        self.call("cancel", self.approved_start(), "لم يخرج", actor=self.director)
        self.cancel_engagement()
        self.assertEqual(self.letters().count(), 1)

    def test_repeat_does_nothing(self):
        self.cancelled_with_letter()
        before = AuditEvent.objects.count()
        self.assertEqual(self.handle(actor=self.deputy), CancelOutcome.NOTHING)
        self.assertEqual((self.letters().count(), AuditEvent.objects.count()), (2, before))

    def test_reason_not_copied(self):
        self.approved_start()
        self.cancel_engagement()
        entry = self.cancellation_letter()
        texts = [entry.addressee, entry.subject, entry.body, entry.notes, entry.cancelled_reason]
        details = AuditEvent.objects.filter(object_type="Entry").values_list("detail", flat=True)
        self.assertNotIn(CANCEL_REASON, json.dumps([texts, list(details)], ensure_ascii=False))
        page = self.page(self.member_auditor, entry)
        self.assertNotContains(page, CANCEL_REASON)
        self.assertContains(page, "أضف السبب إلى نص الكتاب بصياغتك")

    def test_reminder_is_for_who_may_edit_the_draft(self):
        reminder = "أضف السبب إلى نص الكتاب بصياغتك"
        start, entry = self.cancelled_with_letter()
        self.assertNotContains(self.page(self.member_auditor, start), reminder)
        self.submitted(entry, self.director)
        self.assertNotContains(self.page(self.member_auditor, entry), reminder)

    def test_top_secret_start_letter_gives_top_secret_cancellation(self):
        start = self.approved_start()
        self.call("reclassify", start, "top_secret", "limited_distribution", actor=self.director)
        self.cancel_engagement()
        entry = self.cancellation_letter()
        self.assertEqual((entry.classification, entry.circulation_scope), ("top_secret", "limited_distribution"))
        self.assertEqual(self.get(self.member_auditor, "entry_detail", entry.pk).status_code, 404)

    def test_director_who_cancelled_approves_directly(self):
        _start, entry = self.cancelled_with_letter()
        entry = self.approve(self.submitted(entry, self.director))
        self.assertEqual((entry.status, entry.approved_by), (Status.APPROVED, self.director))


class DeletedLetterNoticeTests(EngagementLetterTestCase):
    """تنبيهات كتاب حُذف رابطها يعيد 404، فلا تبقى غير مقروءة."""

    def unread(self, entry=None):
        rows = Notification.objects.filter(target_type="correspondence", read_at=None)
        return rows.filter(target_id=str(entry.pk)) if entry else rows

    def test_cancelling_the_engagement_settles_the_notices_of_its_draft(self):
        other = self.submitted(self.draft(engagement=self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))), self.division_head)
        entry = self.submitted(self.draft(), self.member_auditor)
        kept = self.unread(other).count()
        self.assertTrue(kept)
        self.assertTrue(self.unread(entry).exists())
        with CaptureQueriesContext(connection) as captured:
            self.cancel_engagement()
        self.assertTrue(self.fresh(entry).is_deleted)
        self.assertFalse(self.unread(entry).exists())
        self.assertEqual(self.unread(other).count(), kept)
        self.assertTrue(any(sql["sql"].startswith('UPDATE "notifications_notification"') for sql in captured.captured_queries))

    def test_deleting_a_returned_draft_settles_its_notices(self):
        entry = self.submitted(self.draft(self.division_head), self.member_auditor)
        self.call("return_to_draft", entry, "ناقص", actor=self.director)
        self.assertEqual({row.event_code for row in self.unread(entry)}, {"correspondence_pending", "correspondence_decided"})
        with CaptureQueriesContext(connection) as captured:
            self.call("delete_draft", entry, actor=self.director)
        assert_rows_locked_before_first_event(self, captured)
        self.assertFalse(self.unread(entry).exists())

    def test_failed_deletion_leaves_them_unread(self):
        entry = self.submitted(self.draft(), self.member_auditor)
        self.mark_cancelled()
        before = self.unread(entry).count()
        with mock.patch("apps.correspondence.common.auditlog.record", side_effect=RuntimeError("audit down")):
            self.assertRefused(self.handle, error=RuntimeError)
        self.assertEqual(self.unread(entry).count(), before)


class LetterFactsTests(EngagementLetterTestCase):
    """في صفحة الكتاب: غرضه، والكتاب الذي يشير إليه، ونسخة قالبه (§5.4)."""

    def detail(self, user, entry, prefix=""):
        response = self.as_user(user).get(prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
        self.assertEqual(response.status_code, 200)
        return response

    def test_cancellation_letter_tells_its_purpose_and_links_the_letter_it_refers_to(self):
        start, entry = self.cancelled_with_letter()
        link = reverse("correspondence:entry_detail", args=[start.pk])
        for prefix, purpose, label in (("", "إلغاء مهمة", "يشير إلى"), ("/en", "Engagement cancellation", "Refers to")):
            page = self.detail(self.member_auditor, entry, prefix)
            self.assertContains(page, f"<dd>{purpose}</dd>")
            self.assertContains(page, f"<dt>{label}</dt>")
            self.assertContains(page, f'href="{prefix + link}"')
        self.assertNotContains(self.detail(self.member_auditor, start), "<dt>يشير إلى</dt>")
        self.assertNotContains(self.detail(self.member_auditor, start), "<dt>الغرض</dt>")

    def test_hidden_letter_it_refers_to_leaves_no_trace(self):
        start, entry = self.cancelled_with_letter()
        entry.participants.create(user=self.member_auditor)
        Entry.objects.filter(pk=start.pk).update(classification=Classification.TOP_SECRET)
        page = self.detail(self.member_auditor, entry)
        self.assertNotContains(page, "<dt>يشير إلى</dt>")
        self.assertNotContains(page, str(start.pk))
        self.assertContains(self.detail(self.director, entry), str(start.pk))

    def test_hidden_cancellation_letter_leaves_no_trace_on_its_start_letter(self):
        """صفحة كتاب البدء لمن لا يرى كتاب إلغائه كما هي لو لم يكن له كتاب إلغاء."""
        start, entry = self.cancelled_with_letter()
        self.assertContains(self.detail(self.member_auditor, start), str(entry.pk))
        Entry.objects.filter(pk=entry.pk).update(classification=Classification.TOP_SECRET)
        self.assertContains(self.detail(self.director, start), str(entry.pk))

        def pages():
            return [
                re.sub(r'(?<=")\w{64}(?=")', "", self.detail(user, start, prefix).content.decode())
                for user in (self.member_auditor, self.division_head) for prefix in ("", "/en")
            ]

        hidden = pages()
        for html in hidden:
            self.assertNotIn(str(entry.pk), html)
        Entry.objects.filter(pk=entry.pk).update(is_deleted=True)
        self.assertEqual(hidden, pages())

    def test_template_version_is_shown(self):
        version = self.activate_new_version(subject="موضوع آخر.")
        page = self.detail(self.member_auditor, self.draft())
        self.assertContains(page, f"<dd>كتاب بدء مهمة غير مجدولة · النسخة {version.version_no}</dd>")
        self.assertNotContains(self.detail(self.member_auditor, self.cancelled_with_letter(self.scheduled_member())[1]), "<dt>القالب</dt>")

    def scheduled_member(self):
        engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
        self.add_member(engagement, self.member_auditor)
        return engagement

    def test_letters_have_one_english_name(self):
        start, entry = self.cancelled_with_letter()
        self.assertContains(self.detail(self.director, start, "/en"), "Engagement start letter")
        for page in (self.detail(self.director, start, "/en"), self.detail(self.director, entry, "/en")):
            self.assertNotContains(page, "Task start")
            self.assertNotContains(page, "Task cancelled")


class CancellationFailureTests(EngagementLetterTestCase):
    """فشل الكتاب، أياً كان، لا يمنع إلغاء المهمة ولا يرجعه."""

    def assertCancelledWithWarning(self, response, engagement):
        engagement.refresh_from_db()
        self.assertEqual((engagement.status, engagement.cancelled_reason), (EngagementStatus.CANCELLED, CANCEL_REASON))
        self.assertTrue(self.events("engagement_status_changed").filter(object_id=str(engagement.pk)).exists())
        self.assertRedirects(response, reverse("engagements:engagement_detail", args=[engagement.pk]))
        self.assertEqual([message.level_tag for message in response.context["messages"]], ["warning"])
        self.assertContains(response, CANCEL_WARNING)

    def failures(self):
        yield "audit", mock.patch("apps.correspondence.common.auditlog.record", side_effect=RuntimeError("audit down"))
        yield "database", mock.patch.object(Entry, "save", side_effect=StartPageTests.break_the_transaction)

    def test_failure_does_not_stop_cancellation(self):
        for name, failure in self.failures():
            with self.subTest(name, start="draft"):
                engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                entry = self.draft(engagement=engagement)
                with failure, self.assertLogs("apps.engagements.views", "ERROR"):
                    self.assertCancelledWithWarning(self.cancel_engagement(engagement), engagement)
                self.assertFalse(self.fresh(entry).is_deleted)
                self.assertRefused(self.call, "submit", entry, actor=self.director)
        for name, failure in self.failures():
            with self.subTest(name, start="approved"):
                engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                start = self.approved_start(engagement)
                with failure, self.assertLogs("apps.engagements.views", "ERROR"):
                    self.assertCancelledWithWarning(self.cancel_engagement(engagement), engagement)
                self.assertEqual(self.letters(engagement).get(), start)
                self.assertContains(self.tab(self.director, engagement), CREATE_CANCELLATION)

    def test_server_log_has_no_letter_text(self):
        """يُسجَّل معرّف المهمة وصنف الخطأ وموضعه، لا رسالته: خطأ القاعدة قد يحمل صف الكتاب."""
        start = self.approved_start()
        error = RuntimeError(f"DETAIL: Failing row contains ({start.addressee}, {start.body})")
        with mock.patch.object(outgoing, "_record_created", side_effect=error):
            with self.assertLogs("apps.engagements.views", "ERROR") as logged:
                self.cancel_engagement()
        output = "".join(logged.output)
        self.assertIn(str(self.engagement.pk), output)
        self.assertIn("RuntimeError", output)
        for text in ("DETAIL", start.addressee, start.body, CANCEL_REASON):
            self.assertNotIn(text, output)

    def test_retry_deletes_draft_and_pending(self):
        for name in ("draft", "pending"):
            for user in (self.director, self.deputy):
                with self.subTest(name, user=user.username):
                    engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                    entry = self.draft(engagement=engagement)
                    if name == "pending":
                        self.submitted(entry, self.director)
                    self.mark_cancelled(engagement)
                    self.assertContains(self.tab(user, engagement), LEFTOVER)
                    response = self.as_user(user).post(self.retry_url(engagement), follow=True)
                    self.assertRedirects(response, reverse("engagements:engagement_detail", args=[engagement.pk]) + "?tab=letters")
                    self.assertTrue(self.fresh(entry).is_deleted)
                    self.assertIn("حُذفت مسودة كتاب البدء", self.messages(response))
                    self.assertNotContains(response, LEFTOVER)
                    self.assertNotContains(response, RETRY)

    def test_retry_that_finds_nothing_says_so(self):
        self.draft()
        for prepare in (lambda: None, lambda: self.cancel_engagement()):
            prepare()
            before = AuditEvent.objects.count()
            response = self.as_user(self.director).post(self.retry_url(), follow=True)
            self.assertIn("لا شيء يلزم في كتب هذه المهمة", self.messages(response))
            self.assertEqual(AuditEvent.objects.count(), before)

    def test_retry_is_for_the_director_and_deputy(self):
        entry = self.draft()
        self.mark_cancelled()
        for user in (self.division_head, self.member_auditor, self.viewer, self.other_head):
            with self.subTest(user=user.username):
                self.assertEqual(self.as_user(user).post(self.retry_url()).status_code, 403)
        self.assertEqual(self.as_user(self.director).get(self.retry_url()).status_code, 405)
        Engagement.objects.filter(pk=self.engagement.pk).update(is_deleted=True)
        self.assertEqual(self.as_user(self.director).post(self.retry_url()).status_code, 404)
        self.assertFalse(self.fresh(entry).is_deleted)

    def test_delete_draft_still_refuses_pending(self):
        entry = self.submitted(self.draft(), self.director)
        self.mark_cancelled()
        self.assertRefused(self.call, "delete_draft", entry, actor=self.director)

    def test_button_opens_the_missing_letter(self):
        for user in (self.director, self.member_auditor):
            for prefix, message in (("", "أُنشئت مسودة كتاب الإلغاء"), ("/en", "cancellation letter draft was created")):
                with self.subTest(user=user.username, prefix=prefix):
                    engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
                    self.add_member(engagement, self.member_auditor)
                    start = self.approved_start(engagement)
                    self.mark_cancelled(engagement)
                    response = self.as_user(user).post(prefix + self.request_url(engagement, CANCELLATION), follow=True)
                    entry = self.cancellation_letter(engagement)
                    self.assertRedirects(response, prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
                    self.assertContains(response, message)
                    self.assertEqual((entry.refers_to, entry.created_by, self.participants(entry)), (start, user, set()))
                    self.assertIs(self.events("outgoing_created").get(object_id=str(entry.pk)).detail["by_system"], False)
                    self.assertGeneric(user, engagement)

    def assertGeneric(self, user, engagement):
        error = self.assertRefused(self.request, user, engagement=engagement, kind=CANCELLATION)
        self.assertEqual(error.messages, [REFUSAL])


class CancellationNoticeTests(EngagementLetterTestCase):
    def overview(self, user, prefix=""):
        response = self.as_user(user).get(prefix + reverse("engagements:engagement_detail", args=[self.engagement.pk]))
        self.assertEqual(response.status_code, 200)
        return response

    def assertNotice(self, entry, *users):
        """يظهر لهؤلاء برابط الكتاب، ولا يظهر لغيرهم منه شيء."""
        engagement = Engagement.objects.get(pk=self.engagement.pk)
        link = reverse("correspondence:entry_detail", args=[entry.pk])
        for user in (self.director, self.deputy, self.division_head, self.member_auditor, self.other_head, self.viewer):
            for name, response in (("overview", self.overview(user)), ("tab", self.tab(user))):
                with self.subTest(user=user.username, page=name):
                    self.assertEqual(NOTICE in response.content.decode(), user in users)
                    if name == "overview":
                        self.assertEqual(link in response.content.decode(), user in users)
            with self.subTest(user=user.username):
                self.assertEqual(cancellation_to_complete(User.objects.get(pk=user.pk), engagement), entry if user in users else None)

    def test_notice_until_cancellation_letter_approved(self):
        _start, entry = self.cancelled_with_letter()
        everyone = (self.director, self.deputy, self.division_head, self.member_auditor)
        self.assertNotice(entry, *everyone)
        self.assertContains(self.overview(self.director, "/en"), "cancellation letter has not been approved yet")
        self.submitted(entry, self.director)
        self.assertNotice(entry, *everyone)
        self.approve(entry)
        self.assertNotice(entry)

    def test_hidden_when_either_letter_is_hidden(self):
        start, entry = self.cancelled_with_letter()
        with self.subTest("cancellation letter alone"):
            self.call("reclassify", entry, "top_secret", "limited_distribution", actor=self.director)
            self.assertNotice(entry, self.director, self.deputy)
        with self.subTest("start letter alone"):
            # من شارك في كتاب الإلغاء يراه وحده
            Entry.objects.filter(pk=start.pk).update(classification="top_secret")
            entry.participants.create(user=self.member_auditor)
            self.assertEqual(self.get(self.member_auditor, "entry_detail", entry.pk).status_code, 200)
            self.assertNotice(entry, self.director, self.deputy)

    def test_no_notice_once_the_start_letter_is_cancelled(self):
        start, entry = self.cancelled_with_letter()
        self.call("cancel", start, "لم يخرج", actor=self.director)
        self.assertNotice(entry)


class CancellationTabTests(EngagementLetterTestCase):
    def states(self):
        """مهمة ملغاة لكل حال من كتبها."""
        def engagement():
            made = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
            self.add_member(made, self.member_auditor)
            return made

        yield "running with a draft", (running := engagement())
        self.draft(engagement=running)
        yield "running with an approved letter", (approved := engagement())
        self.approved_start(approved)
        for name, prepare in (
            ("no letter", lambda made: None),
            ("draft left", lambda made: self.draft(engagement=made)),
            ("pending left", lambda made: self.submitted(self.draft(engagement=made), self.director)),
            ("letter missing", self.approved_start),
            ("start letter cancelled", lambda made: self.call("cancel", self.approved_start(made), "لم يخرج", actor=self.director)),
        ):
            prepare(made := engagement())
            yield name, self.mark_cancelled(made)
        self.cancelled_with_letter(drafted := engagement())
        yield "letter drafted", drafted

    def accepted(self, user, url):
        with transaction.atomic():
            before = AuditEvent.objects.count()
            response = self.as_user(user).post(url)
            done = response.status_code == 302 and AuditEvent.objects.count() > before
            transaction.set_rollback(True)
        return done

    def test_buttons_are_what_the_server_accepts(self):
        """زرّا إنشاء الكتابين وزر «أعد المحاولة»: الظاهر مقبول، والمخفي مرفوض، لكل دور وفي كل حال."""
        make_user("untitled", "head", head_title="")
        offered = set()
        # الحالات تُبنى كلها أولاً، لأن المولِّد يكمل بناء المهمة بعد تسليمها
        for state, engagement in list(self.states()):
            for username in [*self.users, "untitled"]:
                user = User.objects.get(username=username)
                # من لا يرى المراسلات تُفتح له «نظرة عامة»، والجهة المدقَّقة تُمنع من الصفحة
                page = reverse("engagements:engagement_detail", args=[engagement.pk]) + "?tab=letters"
                html = self.as_user(user).get(page).content.decode()
                for button, url in (
                    ("start", self.request_url(engagement)),
                    ("cancellation", self.request_url(engagement, CANCELLATION)),
                    ("retry", self.retry_url(engagement)),
                ):
                    with self.subTest(state=state, user=username, button=button):
                        shown = f'action="{url}"' in html
                        accepted = self.accepted(user, url)
                        if button == "retry" and state == "letter missing" and accepted:
                            # المعالجة نفسها تنشئ الكتاب، وزره أدلّ عليه
                            self.assertFalse(shown)
                            continue
                        self.assertEqual(shown, accepted)
                        if shown:
                            offered.add((state, button))
        self.assertEqual(offered, {("draft left", "retry"), ("pending left", "retry"), ("letter missing", "cancellation")})

    def test_leftover_is_told_to_who_sees_the_letter(self):
        self.draft()
        self.mark_cancelled()
        self.assertIn(LEFTOVER, self.tab_html(self.member_auditor))
        self.assertNotIn(RETRY, self.tab_html(self.member_auditor))
        self.assertIn(RETRY, self.tab_html(self.director))
        self.assertContains(self.tab(self.director, prefix="/en"), "Try again")

    def test_tab_shows_no_trace_of_hidden_letters(self):
        bare = self.mark_cancelled(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
        secret = {"classification": Classification.TOP_SECRET}
        left = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS), **secret)
        missing = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS), **secret)
        drafted = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS), **secret)
        self.draft(engagement=left)
        self.approved_start(missing)
        self.cancelled_with_letter(drafted)
        self.mark_cancelled(left)
        self.mark_cancelled(missing)
        for user in (self.division_head, self.member_auditor):
            for name, engagement in (("left", left), ("missing", missing), ("drafted", drafted)):
                with self.subTest(name, user=user.username):
                    self.assertEqual(self.tab_html(user, engagement), self.tab_html(user, bare))


class CancellationGateTests(EngagementLetterTestCase):
    """كتاب الإلغاء لمهمة ملغاة وكتاب بدئها قائم، عند التقديم وعند الاعتماد."""

    def assertBlocked(self, entry, reason):
        """لا يُقدَّم ولا يُعتمد، والسبب ظاهر."""
        with self.subTest(step="submit"):
            self.assertIn(reason, self.assertRefused(self.call, "submit", entry, actor=self.director).messages[0])
            page = self.page(self.director, entry)
            self.assertFalse(page.context["can"]["submit"])
            self.assertContains(page, reason)
        Entry.objects.filter(pk=entry.pk).update(status=Status.PENDING)
        with self.subTest(step="approve"):
            self.assertIn(reason, self.assertRefused(self.approve, entry).messages[0])
            page = self.page(self.director, entry)
            self.assertFalse(page.context["can"]["approve"])
            self.assertContains(page, reason)

    def test_start_letter_refused_after_cancellation(self):
        draft = self.draft()
        self.mark_cancelled()
        self.assertBlocked(draft, "أُلغيت مهمة هذا الكتاب")
        self.assertEqual(self.assertRefused(self.request, self.director).messages, [REFUSAL])
        self.assertIsNone(create_start_draft(self.engagement.pk, actor=self.director, ip=IP))

    def test_cancellation_refused_when_start_letter_cancelled(self):
        start, entry = self.cancelled_with_letter()
        self.call("cancel", start, "لم يخرج", actor=self.director)
        self.assertBlocked(entry, "الكتاب الذي يشير إليه هذا الكتاب لم يعد ساري العدد")

    def test_who_may_not_delete_is_told_whom_to_ask(self):
        """عضو الفريق يقدّم مسودة المدير ولا يحذفها."""
        start, entry = self.cancelled_with_letter()
        self.call("cancel", start, "لم يخرج", actor=self.director)
        for prefix, text in (("", "أو اطلب من المدير حذفه"), ("/en", "or ask the Head of Department to delete it")):
            page = self.as_user(self.member_auditor).get(prefix + reverse("correspondence:entry_detail", args=[entry.pk]))
            self.assertFalse(page.context["can"]["delete"])
            self.assertContains(page, text)

    def test_way_out_after_the_start_letter_was_cancelled(self):
        """الرسالة تدل على الإعادة ثم الحذف، ولا تذكر كتاب البدء ولا عدده لأن قارئها قد لا يراه."""
        start, entry = self.cancelled_with_letter()
        self.submitted(entry, self.director)
        self.call("cancel", start, "لم يخرج", actor=self.director)
        reason = self.assertRefused(self.approve, entry).messages[0]
        for word in ("أعده إلى مسودة", "احذفه"):
            self.assertIn(word, reason)
        for word in ("البدء", start.reference):
            self.assertNotIn(word, reason)
        self.call("return_to_draft", entry, "كتاب البدء أُلغي", actor=self.director)
        self.assertEqual(self.assertRefused(self.call, "submit", entry, actor=self.director).messages, [reason])
        self.call("delete_draft", entry, actor=self.director)
        self.assertTrue(self.fresh(entry).is_deleted)

    def test_cancellation_refused_while_the_engagement_runs(self):
        _start, entry = self.cancelled_with_letter()
        self.started()
        self.assertBlocked(entry, "مهمة هذا الكتاب غير ملغاة")

    def test_issued_start_letter_still_stands(self):
        start, entry = self.cancelled_with_letter()
        self.sign(start, self.director)
        self.assertEqual(self.approve(self.submitted(entry, self.director)).status, Status.APPROVED)


class CancellationClassificationTests(EngagementLetterTestCase):
    """كتاب الإلغاء يحمل عدد كتاب البدء ومخاطَبه، فلا يقل تصنيفه عنه (القرار 8)."""

    def reclassify(self, entry, classification, scope="limited_distribution", actor=None):
        return self.call("reclassify", entry, classification, scope, actor=actor or self.director)

    def levels(self, entry):
        entry = self.fresh(entry)
        return entry.classification, entry.circulation_scope

    def test_raising_start_letter_raises_cancellation(self):
        for name in ("draft", "numbered", "cancelled"):
            with self.subTest(name):
                engagement = self.started(
                    self.make_engagement(Division.IT_PAYMENT_SYSTEMS), classification="restricted", circulation_scope="internal"
                )
                start, entry = self.cancelled_with_letter(engagement)
                if name != "draft":
                    self.approve(self.submitted(entry, self.director))
                if name == "cancelled":
                    self.call("cancel", entry, "لم يخرج", actor=self.director)
                hashes = list(entry.files.values_list("sha256", flat=True))
                fingerprint, status = self.seen(entry), self.fresh(entry).status
                self.reclassify(start, "top_secret")
                self.assertEqual(self.levels(start), ("top_secret", "limited_distribution"))
                self.assertEqual(self.levels(entry), ("top_secret", "limited_distribution"))
                self.assertEqual((self.fresh(entry).status, self.seen(entry)), (status, fingerprint))
                self.assertEqual(list(entry.files.values_list("sha256", flat=True)), hashes)
                if hashes:
                    self.assertEqual(files.read_verified(self.original(entry)), PDF)
                events = self.events("entry_reclassified")
                detail = events.get(object_id=str(entry.pk)).detail
                self.assertIs(detail["follows_start_letter"], True)
                self.assertEqual((detail["old_classification"], detail["new_classification"]), ("restricted", "top_secret"))
                self.assertNotIn("follows_start_letter", events.get(object_id=str(start.pk)).detail)

    def test_each_level_follows_alone_and_never_down(self):
        engagement = self.started(classification="restricted", circulation_scope="internal")
        start, entry = self.cancelled_with_letter(engagement)
        self.reclassify(entry, "top_secret", "internal")
        self.reclassify(start, "secret", "limited_distribution")
        self.assertEqual(self.levels(entry), ("top_secret", "limited_distribution"))
        before = self.events("entry_reclassified").count()
        self.reclassify(start, "public", "public")
        self.assertEqual(self.levels(entry), ("top_secret", "limited_distribution"))
        self.assertEqual(self.events("entry_reclassified").count(), before + 1)

    def test_deleted_letter_is_left_alone(self):
        start, entry = self.cancelled_with_letter()
        self.call("delete_draft", entry, actor=self.director)
        self.reclassify(start, "top_secret")
        self.assertEqual(self.levels(entry)[0], "secret")

    def test_cancellation_not_lowered_below_start_letter(self):
        start, entry = self.cancelled_with_letter(self.started(classification="secret", circulation_scope="internal"))
        self.reclassify(entry, "top_secret")
        for lower in (("restricted", "limited_distribution"), ("top_secret", "public")):
            with self.subTest(lower):
                self.assertIn("كتاب البدء", self.assertRefused(self.reclassify, entry, *lower).messages[0])
        form = self.page(self.director, entry).context["reclassify_form"]
        self.assertEqual([value for value, _label in form.fields["classification"].choices], ["secret", "top_secret"])
        self.assertEqual([value for value, _label in form.fields["circulation_scope"].choices], ["internal", "limited_distribution"])
        self.reclassify(entry, "secret", "internal")
        self.assertEqual(self.levels(entry), ("secret", "internal"))
        self.reclassify(start, "restricted", "internal")
        self.reclassify(entry, "restricted", "internal")
        self.assertEqual(self.levels(entry), ("restricted", "internal"))

    def test_audit_failure_changes_neither(self):
        start, _entry = self.cancelled_with_letter()
        real, calls = outgoing.record.__globals__["auditlog"].record, []

        def fail_on_the_second(*args, **kwargs):
            calls.append(args)
            if len(calls) == 2:
                raise RuntimeError("audit down")
            return real(*args, **kwargs)

        with mock.patch("apps.correspondence.common.auditlog.record", side_effect=fail_on_the_second):
            self.assertRefused(self.reclassify, start, "top_secret", error=RuntimeError)


class CancelReasonOnPageTests(EngagementLetterTestCase):
    def test_letter_with_a_standing_reference_says_why_it_cannot_be_cancelled(self):
        start, entry = self.cancelled_with_letter()
        why = "يشير إلى هذا الكتاب الكتاب المعتمد"
        cancel = f'action="{reverse("correspondence:cancel", args=[start.pk])}"'
        self.assertContains(self.page(self.director, start), cancel)
        entry = self.approve(self.submitted(entry, self.director))
        for user in (self.director, self.deputy):
            with self.subTest(user=user.username):
                page = self.page(user, start)
                self.assertContains(page, f"{why} {entry.reference}؛ ألغه أولاً.")
                self.assertNotContains(page, cancel)
        for user in (self.division_head, self.member_auditor):
            with self.subTest(user=user.username):
                page = self.page(user, start)
                self.assertNotContains(page, why)
                # عدده في القيود المرتبطة وحدها، لأنه يراه
                self.assertContains(page, entry.reference, count=1)
                self.assertEqual(page.context["linked"], [entry])
        self.assertNotContains(self.page(self.director, entry), why)
        self.call("cancel", entry, "لم يخرج", actor=self.director)
        page = self.page(self.director, start)
        self.assertNotContains(page, why)
        self.assertContains(page, cancel)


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

    def assertLocks(self, action, *tables):
        """الجداول التي تُقفل صفوفها، بترتيبها، وكلها قبل أول حدث."""
        with CaptureQueriesContext(connection) as captured:
            action()
        assert_rows_locked_before_first_event(self, captured)
        locks = [q["sql"].split(' FROM "')[1].split('"')[0] for q in captured.captured_queries if " FOR UPDATE" in q["sql"]]
        self.assertEqual([table for table in locks if not table.startswith("auditlog_")], list(tables))
        return captured

    def test_cancellation_locks_the_engagement_then_the_start_letter(self):
        rows = ("engagements_engagement", "correspondence_entry")
        self.draft()
        self.mark_cancelled()
        with self.subTest("delete"):
            self.assertLocks(self.handle, *rows)
        engagement = self.started(self.make_engagement(Division.IT_PAYMENT_SYSTEMS))
        self.approved_start(engagement)
        self.mark_cancelled(engagement)
        with self.subTest("draft"):
            self.assertLocks(lambda: self.handle(engagement), *rows)
        self.call("delete_draft", self.cancellation_letter(engagement), actor=self.director)
        with self.subTest("button"):
            self.assertLocks(lambda: self.request(self.director, engagement, CANCELLATION), *rows)

    def test_classification_locks_the_start_letter_first(self):
        start, entry = self.cancelled_with_letter()
        for target in (start, entry):
            with self.subTest(target.kind):
                captured = self.assertLocks(
                    lambda: self.call("reclassify", target, "top_secret", target.circulation_scope, actor=self.director),
                    "correspondence_entry", "correspondence_entry",
                )
                first = next(q["sql"] for q in captured.captured_queries if " FOR UPDATE" in q["sql"])
                self.assertIn(start.pk.hex, first.replace("-", ""))
            Entry.objects.update(classification="secret")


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

    def open_letters(self):
        """ما يلزم لتقديم كتاب واعتماده: رقم افتتاح، وملف مولَّد وهمي في مجلد مؤقت."""
        open_register()
        media = tempfile.mkdtemp(prefix="correspondence-engagement-")
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        patcher = mock.patch(RENDER, return_value=PDF)
        patcher.start()
        self.addCleanup(patcher.stop)

    def new_engagement(self):
        first = Engagement.objects.get(pk=self.engagement.pk)
        made = Engagement.objects.create(
            engagement_year=2026, sequence=next_sequence(2026), quarter="q4", is_unscheduled=True, commission_ref="تكليف",
            division=Division.CONTROL, title_ar="مهمة", linked_entity=first.linked_entity, engagement_type="technical",
            audit_method="desk", lead_supervisor=self.director,
        )
        Engagement.objects.filter(pk=made.pk).update(status=EngagementStatus.IN_PROGRESS, started_at=timezone.now())
        return made

    def act(self, name, entry, actor=None):
        seen = {} if name == "cancel" else seen_now(entry)
        args = ("لم يخرج",) if name == "cancel" else ()
        return getattr(outgoing, name)(entry.pk, *args, actor=actor or self.director, ip=IP, **seen)

    def cancelling(self, engagement):
        """«إلغاء المهمة» من صفحتها؛ والجلسة تُفتح قبل السباق."""
        client = PageMixin().as_user(self.deputy)
        url = reverse("engagements:engagement_cancel", args=[engagement.pk])

        def cancel():
            self.assertEqual(client.post(url, {"cancelled_reason": CANCEL_REASON}).status_code, 302)

        return cancel

    def live(self, engagement, **fields):
        return Entry.objects.filter(engagement=engagement, is_deleted=False, **fields)

    def assertHandled(self, engagement):
        """مهما كان الترتيب: لا كتاب بدء بلا رقم، ولكل كتاب بدء مرقّم مسودة إلغاء واحدة، ولا تحذير بقي."""
        engagement.refresh_from_db()
        self.assertEqual(engagement.status, EngagementStatus.CANCELLED)
        start = self.live(engagement, kind=Kind.START)
        self.assertFalse(start.filter(number=None).exists())
        self.assertEqual(self.live(engagement, purpose=CANCELLATION).count(), start.count())

    def test_cancelling_meets_creation_submission_and_approval_of_the_start_letter(self):
        self.open_letters()
        refused = (ValidationError, Http404)
        for _ in range(3):
            for name in ("create", "submit", "approve"):
                engagement = self.new_engagement()
                if name == "create":
                    def action(pk=engagement.pk):
                        request_letter(pk, "start", actor=self.director, ip=IP)
                else:
                    entry = create_start_draft(engagement.pk, actor=self.director, ip=IP)
                    if name == "approve":
                        self.act("submit", entry)

                    def action(name=name, entry=entry):
                        self.act(name, entry)
                with self.subTest(name):
                    cancelled, _other = race(self.cancelling(engagement), action, refused=refused)
                    self.assertEqual(cancelled, "ok")
                    self.assertHandled(engagement)

    def test_retry_meets_the_automatic_handling(self):
        self.open_letters()
        for numbered, expected in ((False, CancelOutcome.DRAFT_DELETED), (True, CancelOutcome.LETTER_DRAFTED)):
            engagement = self.new_engagement()
            entry = create_start_draft(engagement.pk, actor=self.director, ip=IP)
            if numbered:
                self.act("approve", self.act("submit", entry))
            Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.CANCELLED, cancelled_reason="سبب")
            outcomes = []

            def handle(actor):
                return lambda: outcomes.append(engagement_cancelled(engagement.pk, actor=actor, ip=IP))

            with self.subTest(numbered=numbered):
                self.assertEqual(race(handle(self.director), handle(self.deputy)), ["ok", "ok"])
                self.assertCountEqual(outcomes, [expected, CancelOutcome.NOTHING])
                self.assertHandled(engagement)

    def test_approving_the_cancellation_letter_meets_cancelling_the_start_letter(self):
        self.open_letters()
        for _ in range(3):
            engagement = self.new_engagement()
            start = self.act("approve", self.act("submit", create_start_draft(engagement.pk, actor=self.director, ip=IP)))
            Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.CANCELLED, cancelled_reason="سبب")
            engagement_cancelled(engagement.pk, actor=self.director, ip=IP)
            entry = self.act("submit", self.live(engagement, purpose=CANCELLATION).get())
            results = race(lambda: self.act("approve", entry), lambda: self.act("cancel", start, self.deputy))
            self.assertCountEqual(results, ["ok", "refused"])
            start.refresh_from_db()
            entry.refresh_from_db()
            expected = ("approved", "approved") if results[0] == "ok" else ("cancelled", "pending")
            self.assertEqual((start.status, entry.status), expected)

    def test_raising_the_start_letter_meets_drafting_its_cancellation(self):
        """أياً كان الأسبق: لا يبقى كتاب الإلغاء دون تصنيف كتاب البدء."""
        self.open_letters()
        for _ in range(3):
            engagement = self.new_engagement()
            start = self.act("approve", self.act("submit", create_start_draft(engagement.pk, actor=self.director, ip=IP)))
            Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.CANCELLED, cancelled_reason="سبب")
            results = race(
                lambda: engagement_cancelled(engagement.pk, actor=self.director, ip=IP),
                lambda: entries.reclassify(start.pk, "top_secret", "limited_distribution", actor=self.deputy, ip=IP),
            )
            self.assertEqual(results, ["ok", "ok"])
            self.assertEqual({entry.classification for entry in self.live(engagement)}, {"top_secret"})
            self.assertHandled(engagement)
