"""مُعدّو التقرير من فريق المهمة: من هم، ومنعهم من مراجعته واعتماده، ولا إرسال بلا مراجع ومعتمد مستقلين (PRD 9.3، docs/specs/reporting.md §2.6)."""
import uuid
from datetime import timedelta
from threading import Event
from unittest import mock, skipUnless

from django.contrib.messages.storage.cookie import CookieStorage
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import ProtectedError
from django.test import RequestFactory, TransactionTestCase, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import Division, User
from apps.auditlog.models import AuditEvent
from apps.engagements import views as engagement_views
from apps.engagements.models import Engagement, EngagementMember, EngagementStatus, IndependenceDeclaration
from apps.reports import actions
from apps.reports import views as report_views
from apps.reports.models import LEGACY_TEMPLATE, PeriodicReport, ReportPreparer, ReportState, ReportType
from apps.universe.models import AuditableEntity, EntityType
from tests import test_correspondence_reports as correspondence_reports
from tests.base import REPORT_DETAILS, assert_rows_locked_before_first_event, make_user, race, wait_until_blocked
from tests.test_correspondence_archive import DECEMBER
from tests.test_correspondence_reports import Boom, ReportTestCase, text_of
from tests.test_report_actions import url_in

MEMBER, LEAD = EngagementMember.TeamRole.MEMBER, EngagementMember.TeamRole.LEAD_SUPERVISOR
NOT_REVIEWER = {
    "ar": "مراجع التقرير يجب أن يختلف عن مُعِدّه (فصل المهام).",
    "en": "The report reviewer must be different from its preparer (segregation of duties).",
}
NOT_APPROVER = {
    "ar": "معتمد التقرير يجب أن يختلف عن مُعِدّه وعن مراجعه (فصل المهام).",
    "en": "The report approver must be different from its preparer and its reviewer (segregation of duties).",
}
CHANGE_TEAM = {
    "ar": "لا يُرسل التقرير: فريق المهمة لا يترك له مراجعاً ومعتمداً مختلفين من غير مُعدّيه (فصل المهام). "
    "اطلب تعديل فريق المهمة ثم أرسله.",
    "en": "The report cannot be submitted: the engagement team leaves no separate reviewer and approver who did not prepare it "
    "(segregation of duties). Ask for the engagement team to be changed, then submit it.",
}
NEED_PEOPLE = {
    "ar": "لا يبقى للتقرير مراجع ومعتمد مختلفان من غير مُعدّيه (فصل المهام). يلزم مراجع مستقل آخر، أو معتمد مستقل آخر "
    "محدد الصفة؛ فإن لم يوجد فاطلب من مدير النظام توفيره.",
    "en": "No separate reviewer and approver who did not prepare the report would remain (segregation of duties). Another "
    "independent reviewer, or another independent approver with a set title, is needed; if there is none, ask the system "
    "administrator to provide one.",
}


class PreparersTestCase(ReportTestCase):
    """فريق المهمة: member_auditor عضو. والمديران ومسؤولو الشعب خارجه."""

    def join(self, user, minutes=0, role=MEMBER, engagement=None, **fields):
        return EngagementMember.objects.create(
            engagement=engagement or self.engagement, user=user, role_in_team=role,
            assigned_at=DECEMBER + timedelta(minutes=minutes), **fields,
        )

    def leave(self, user):
        EngagementMember.objects.get(engagement=self.engagement, user=user).delete()

    def only(self, *users):
        """لا يبقى غيرهم ممن يراجع أو يعتمد."""
        User.objects.filter(role__code__in=("head", "supervisor")).exclude(pk__in=[u.pk for u in users]).update(is_active=False)

    def draft(self, **fields):
        return self.make_report(ReportState.DRAFT, **fields)

    def post(self, name, report, actor, lang="ar"):
        return self.as_user(actor).post(url_in(lang, f"reports:{name}", report.pk), follow=True)

    def view(self, report, actor, lang="ar"):
        return self.as_user(actor).get(url_in(lang, "reports:report_detail", report.pk)).content.decode()

    def offers(self, name, report, actor, lang="ar"):
        return f'"{url_in(lang, f"reports:{name}", report.pk)}"' in self.view(report, actor, lang)

    def submit(self, report, actor=None):
        self.post("report_submit_review", report, actor or self.member_auditor)
        report = self.now(report)
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        return report

    def send_back(self, report):
        self.post("report_return_draft", report, self.division_head)
        report = self.now(report)
        self.assertEqual(report.state, ReportState.DRAFT)
        return report

    def rows(self, report):
        return {row.user: row.position for row in ReportPreparer.objects.filter(report=report).select_related("user")}

    def assertPrinted(self, report, *users):
        """الأسماء المطبوعة بترتيبها، في الصفحة أيضاً باللغتين."""
        report = self.now(report)
        self.assertEqual(report.printed_preparers(), list(users))
        for lang, label, comma in (("ar", "أُعدَّ بواسطة", "،"), ("en", "Prepared by", ",")):
            self.assertIn(
                f'{label}</th><td>{f"{comma} ".join(f"<bdi>{user}</bdi>" for user in users)}</td>', self.view(report, self.viewer, lang)
            )

    def assertBarred(self, report, *users):
        """الصفحة والخادم والنموذج: لا مراجعة ولا اعتماد لأي منهم."""
        report = self.now(report)
        for user in users:
            for lang in ("ar", "en"):
                with self.subTest(user=user.username, lang=lang):
                    PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=None)
                    self.assertFalse(self.offers("report_review", report, user, lang))
                    self.assertContains(self.post("report_review", report, user, lang), NOT_REVIEWER[lang])
                    self.assertIsNone(self.now(report).reviewed_by)
                    PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=self.other_head)
                    self.assertFalse(self.offers("report_approve", report, user, lang))
                    self.assertContains(self.post("report_approve", report, user, lang), NOT_APPROVER[lang])
                    self.assertEqual(self.now(report).state, ReportState.UNDER_REVIEW)
            with self.subTest(user=user.username, how="النموذج"):
                PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=None)
                row = self.now(report)
                row.reviewed_by = user
                with self.assertRaisesMessage(ValidationError, NOT_REVIEWER["ar"]):
                    row.save()
                PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=self.other_head)
                row = self.now(report)
                row.state, row.approved_by = ReportState.APPROVED, user
                with self.assertRaisesMessage(ValidationError, NOT_APPROVER["ar"]):
                    row.save()
        PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=None)


class PreparerTests(PreparersTestCase):
    def test_every_team_member_is_a_preparer_and_supervisor_is_not(self):
        self.join(self.other_auditor, 2)
        self.join(self.director, 3)
        self.join(self.division_head, 1, role=LEAD)
        draft = self.draft()
        self.assertPrinted(draft, self.other_auditor, self.director, self.member_auditor)  # من الفريق الآن
        self.assertEqual(self.rows(draft), {})
        report = self.submit(draft)
        self.assertEqual(self.rows(report), {self.other_auditor: 1, self.director: 2, self.member_auditor: 3})
        self.assertEqual(report.preparer_ids(), {self.member_auditor.pk, self.other_auditor.pk, self.director.pk})
        self.assertPrinted(report, self.other_auditor, self.director, self.member_auditor)
        self.assertTrue(self.offers("report_review", report, self.division_head))
        self.post("report_review", report, self.division_head)
        self.assertEqual(self.now(report).reviewed_by, self.division_head)

    def test_no_preparer_reviews_or_approves(self):
        self.join(self.director)
        report = self.submit(self.draft())
        self.assertBarred(report, self.director)
        self.assertFalse(self.events("report_reviewed").exists() or self.events("report_approved").exists())
        # الصف المقفل لا نسخة الصفحة: صار مُعِدّاً بعد فتحها
        late = self.make_report()
        self.assertTrue(self.offers("report_approve", late, self.deputy))
        ReportPreparer.objects.create(report=late, user=self.deputy)
        self.assertContains(self.post("report_approve", late, self.deputy), NOT_APPROVER["ar"])
        self.assertEqual(self.now(late).state, ReportState.UNDER_REVIEW)

    def test_model_refuses_even_if_the_shared_check_is_bypassed(self):
        self.join(self.director)
        report = self.submit(self.draft())
        with mock.patch.object(actions, "refusal", return_value=None):
            self.assertContains(self.post("report_review", report, self.director), NOT_REVIEWER["ar"])
            self.post("report_review", report, self.division_head)
            self.assertContains(self.post("report_approve", report, self.director), NOT_APPROVER["ar"])
        self.assertEqual((self.now(report).state, self.now(report).reviewed_by), (ReportState.UNDER_REVIEW, self.division_head))

    def test_model_refuses_a_preparer_set_as_reviewer_with_the_submission(self):
        self.join(self.director)
        draft = self.draft()
        draft.state, draft.submitted_by, draft.reviewed_by = ReportState.UNDER_REVIEW, self.member_auditor, self.director
        with self.assertRaisesMessage(ValidationError, NOT_REVIEWER["ar"]):
            draft.save()
        self.assertEqual((self.now(draft).state, self.rows(draft)), (ReportState.DRAFT, {}))

    def test_model_writes_the_preparers_with_every_submission(self):
        """لا إرسال بلا صفوفه ولو لم يمر بالعرض."""
        self.join(self.other_auditor)
        draft = self.draft()
        draft.state, draft.submitted_by = ReportState.UNDER_REVIEW, self.member_auditor
        draft.save()
        created = PeriodicReport.objects.create(
            report_type=ReportType.ENGAGEMENT_RESULTS, engagement=self.engagement, period_year=2026, report_number=950,
            created_by=self.preparer, state=ReportState.UNDER_REVIEW, submitted_by=self.preparer,
        )
        self.assertEqual(self.rows(draft), {self.other_auditor: 1, self.member_auditor: 2})
        self.assertEqual(self.rows(created), {self.preparer: 1, self.other_auditor: 2, self.member_auditor: 3})
        self.assertEqual(self.rows(self.make_report()), {})  # ولا يكتبها حفظ آخر

    def test_member_removed_after_submit_still_cannot_review_or_approve(self):
        self.join(self.director)
        report = self.submit(self.draft())
        self.leave(self.director)
        self.assertBarred(report, self.director)
        self.assertPrinted(report, self.director, self.member_auditor)  # أرسله وهو في الفريق

    def test_removed_member_stays_barred_after_return_and_resubmit(self):
        self.join(self.director)
        report = self.send_back(self.submit(self.draft()))
        self.leave(self.director)
        self.assertPrinted(report, self.member_auditor)
        report = self.submit(report)
        self.assertEqual(self.rows(report), {self.member_auditor: 1, self.director: None})
        self.assertPrinted(report, self.member_auditor)
        self.assertBarred(report, self.director)
        # ومن عاد إلى الفريق يعود اسمه بلا صف ثان
        self.join(self.director)
        report = self.submit(self.send_back(report))
        self.assertEqual(self.rows(report), {self.director: 1, self.member_auditor: 2})

    def test_order_is_assignment_order_and_frozen_at_submit(self):
        EngagementMember.objects.filter(user=self.member_auditor).update(assigned_at=DECEMBER + timedelta(minutes=5))
        low, high = sorted((uuid.uuid4(), uuid.uuid4()))
        self.join(self.other_auditor, 1, id=high)
        self.join(self.preparer, 1, id=low)  # الوقت نفسه: يحسمه المعرّف
        report = self.submit(self.draft())
        order = (self.preparer, self.other_auditor, self.member_auditor)
        self.assertPrinted(report, *order)
        self.leave(self.preparer)
        self.join(self.preparer, 9)
        self.join(self.director, 0)
        self.assertPrinted(report, *order)
        self.post("report_review", report, self.division_head)
        self.post("report_approve", report, self.deputy)
        self.assertEqual(self.now(report).state, ReportState.APPROVED)
        self.assertPrinted(report, *order)

    def test_creator_outside_the_team_is_a_preparer(self):
        report = self.submit(self.draft(created_by=self.director), self.director)
        self.assertEqual(self.rows(report), {self.director: 1, self.member_auditor: 2})
        self.assertPrinted(report, self.director, self.member_auditor)
        self.assertBarred(report, self.director)
        # المشرف ليس مُعِدّاً بصفته، ومنشئ التقرير مُعِدّ ولو كان مشرفه
        self.join(self.deputy, role=LEAD)
        report = self.submit(self.draft(created_by=self.deputy), self.deputy)
        self.assertEqual(self.rows(report), {self.deputy: 1, self.member_auditor: 2})

    def test_creator_in_the_team_keeps_his_place(self):
        EngagementMember.objects.filter(user=self.member_auditor).update(assigned_at=DECEMBER + timedelta(minutes=5))
        self.join(self.other_auditor, 1)
        self.assertEqual(self.rows(self.submit(self.draft())), {self.other_auditor: 1, self.member_auditor: 2})

    def test_other_types_without_engagement(self):
        report = self.draft(report_type=ReportType.QUARTERLY, engagement=None)
        self.assertPrinted(report, self.member_auditor)
        report = self.submit(report)
        self.assertEqual(self.rows(report), {self.member_auditor: 1})
        self.assertTrue(self.offers("report_review", report, self.director))

    def test_under_review_before_upgrade_prints_creator_only(self):
        """راجعه عضو فريق قبل الترقية: لا يظهر تحت «إعداد»، ويُعتمد. والإرجاع ثم الإرسال بالقاعدة الجديدة."""
        self.join(self.director)
        reports = [self.make_report(), self.make_report()]
        for report in reports:
            PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=self.director)
            ReportPreparer.objects.create(report=report, user=self.member_auditor, position=1)  # كما تكتبه الهجرة 0011
            self.assertPrinted(report, self.member_auditor)
        self.post("report_approve", reports[0], self.deputy)
        self.assertEqual(self.now(reports[0]).state, ReportState.APPROVED)
        self.assertPrinted(reports[0], self.member_auditor)
        again = self.submit(self.send_back(reports[1]))
        self.assertPrinted(again, self.director, self.member_auditor)
        self.assertBarred(again, self.director)

    def test_report_approved_before_upgrade_shows_its_creator(self):
        self.join(self.other_auditor)
        for state in (ReportState.APPROVED, ReportState.ISSUED, ReportState.CORRECTED):
            with self.subTest(state=state):
                self.assertPrinted(self.make_report(state), self.member_auditor)

    def test_rows_survive_users_and_members(self):
        self.join(self.other_auditor)
        report = self.submit(self.draft())
        self.engagement.members.all().delete()
        with self.assertRaises(ProtectedError):
            self.other_auditor.delete()
        with self.assertRaises(ProtectedError):
            report.delete()
        self.assertEqual(set(self.rows(report)), {self.other_auditor, self.member_auditor})
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReportPreparer.objects.create(report=report, user=self.other_auditor)

    def test_model_deletes_no_row_and_changes_only_the_position(self):
        self.join(self.other_auditor)
        report, other = self.submit(self.draft()), self.draft()
        before = self.rows(report)
        row = report.preparers.get(user=self.other_auditor)
        for name, act in (
            ("النموذج", row.delete), ("الكل", ReportPreparer.objects.all().delete), ("من التقرير", report.preparers.all().delete),
            ("المستخدم", lambda: report.preparers.update(user=self.viewer)), ("التقرير", lambda: report.preparers.update(report_id=other.pk)),
            ("مع الترتيب", lambda: report.preparers.filter(pk=row.pk).update(position=9, user_id=self.viewer.pk)),
        ):
            with self.subTest(name), transaction.atomic(), self.assertRaises(ValidationError):
                act()
        for field, value in (("user", self.viewer), ("report", other)):
            with self.subTest("save", field=field), self.assertRaises(ValidationError):
                changed = self.now(row)
                setattr(changed, field, value)
                changed.save()
        self.assertEqual((self.rows(report), self.rows(other)), (before, {}))
        row.position = 7
        row.save()
        self.assertEqual(self.now(row).position, 7)

    def test_submit_event_lists_preparers(self):
        self.join(self.other_auditor)
        self.join(self.director)
        report = self.send_back(self.submit(self.draft()))
        self.leave(self.director)
        report = self.submit(report)
        ids = sorted(str(user.pk) for user in (self.member_auditor, self.other_auditor, self.director))
        for event in self.events("report_submitted_review").filter(object_id=str(report.pk)):
            self.assertEqual(event.detail["preparers"], ids)
        for lang in ("ar", "en"):
            page = self.as_user(self.director).get(url_in(lang, "auditlog:detail", event.pk))
            for pk in ids:
                self.assertContains(page, pk)

    def test_failed_event_leaves_no_preparers(self):
        draft = self.draft()
        with mock.patch("apps.reports.views.record", side_effect=Boom), self.assertRaises(Boom):
            self.post("report_submit_review", draft, self.member_auditor)
        self.assertEqual((self.now(draft).state, self.rows(draft)), (ReportState.DRAFT, {}))

    @skipUnlessDBFeature("has_select_for_update")
    def test_engagement_is_locked_before_the_report(self):
        report, client = self.draft(), self.as_user(self.member_auditor)
        with CaptureQueriesContext(connection) as captured:
            client.post(url_in("ar", "reports:report_submit_review", report.pk))
        assert_rows_locked_before_first_event(self, captured)
        self.assertEqual(
            correspondence_reports.RollbackTests.locked_tables(self, captured),
            ["engagements_engagement", "reports_periodicreport", "reports_reportpreparer"],
        )


class PathTests(PreparersTestCase):
    """لا يُرسل تقرير لا يصل إلى الاعتماد، ولا يستهلك المعتمد الوحيد نفسه مراجعاً."""

    def assertSubmitRefused(self, report, message, actor=None):
        actor = actor or self.member_auditor
        before = AuditEvent.objects.filter(event_code="report_submitted_review").count()
        for lang, text in message.items():
            with self.subTest(lang=lang):
                page = self.view(report, actor, lang)
                self.assertIn(text, text_of(page))
                self.assertNotIn(f'"{url_in(lang, "reports:report_submit_review", report.pk)}"', page)
                self.assertContains(self.post("report_submit_review", report, actor, lang), text)
                self.assertEqual(self.now(report).state, ReportState.DRAFT)
        self.assertNotIn(message["ar"], text_of(self.view(report, self.viewer)))
        self.assertEqual(AuditEvent.objects.filter(event_code="report_submitted_review").count(), before)

    def test_submit_refused_when_no_independent_path(self):
        self.join(self.director)
        self.only(self.director, self.division_head)
        with self.subTest("المدير الوحيد عضو في الفريق"):
            self.assertSubmitRefused(self.draft(), CHANGE_TEAM)
        self.leave(self.director)
        self.join(self.division_head)
        with self.subTest("فريق لا يترك مراجعاً"):
            report = self.draft()
            self.assertSubmitRefused(report, CHANGE_TEAM)
        self.leave(self.division_head)
        self.submit(report)

    def test_manager_and_deputy_path_accepted(self):
        self.only(self.director, self.deputy)
        report = self.submit(self.draft())
        self.assertTrue(self.offers("report_review", report, self.director))
        self.post("report_review", report, self.director)
        self.post("report_approve", report, self.deputy)
        self.assertEqual((self.now(report).state, self.now(report).approved_by), (ReportState.APPROVED, self.deputy))
        self.submit(self.draft(), self.director)  # المُرسِل يعتمد، والآخر يراجع

    def test_only_approver_cannot_consume_himself_as_reviewer(self):
        self.only(self.director, self.division_head)
        report = self.submit(self.draft())
        for lang, text in NEED_PEOPLE.items():
            with self.subTest(lang=lang):
                self.assertFalse(self.offers("report_review", report, self.director, lang))
                self.assertIn(text, text_of(self.view(report, self.director, lang)))
                self.assertContains(self.post("report_review", report, self.director, lang), text)
                self.assertIsNone(self.now(report).reviewed_by)
        self.assertNotIn(NEED_PEOPLE["ar"], text_of(self.view(report, self.division_head)))
        self.post("report_review", report, self.division_head)
        self.post("report_approve", report, self.director)
        self.assertEqual(self.now(report).state, ReportState.APPROVED)

    def test_review_that_consumes_no_approver_is_accepted(self):
        """فقد المعتمد الوحيد صفته بعد الإرسال: تأكيد غيره لا يستهلك أحداً، فلا يُرفض."""
        self.only(self.director, self.division_head)
        report = self.submit(self.draft())
        self.set_title(self.director, "")
        self.post("report_review", report, self.division_head)
        self.assertEqual(self.now(report).reviewed_by, self.division_head)

    def test_people_who_cannot_act_are_not_counted(self):
        cases = {
            "بلا صفة": {"head_title": ""}, "معطّل": {"is_active": False}, "محذوف": {"is_deleted": True},
        }
        self.only(self.deputy, self.division_head)
        for name, change in cases.items():
            with self.subTest(name), transaction.atomic():
                User.objects.filter(pk=self.deputy.pk).update(**change)
                self.assertSubmitRefused(self.draft(), NEED_PEOPLE)
                transaction.set_rollback(True)
        self.submit(self.draft())

    def test_submitter_is_not_counted_as_the_reviewer(self):
        self.only(self.director, self.deputy)
        draft = self.draft()
        self.set_title(self.deputy, "")  # يراجع ولا يعتمد
        self.assertIsNone(actions.path_problem(draft, self.director))
        self.assertEqual(actions.path_problem(draft, self.deputy), NEED_PEOPLE["ar"])

    def test_only_approver_added_to_team_before_resubmit_is_refused(self):
        self.only(self.director, self.division_head)
        report = self.send_back(self.submit(self.draft()))
        self.join(self.director)
        self.assertSubmitRefused(report, CHANGE_TEAM)
        self.leave(self.director)
        self.submit(report)

    def test_message_when_team_change_cannot_help(self):
        self.only(self.director, self.division_head)
        member = self.join(self.director)
        with self.subTest("وقّع إقرار استقلاليته فلا يُسحب"), transaction.atomic():
            IndependenceDeclaration.objects.create(
                engagement=self.engagement, member=member, declaration_text="إقرار", no_conflict_confirmed=True, declared_by=self.director
            )
            self.assertSubmitRefused(self.draft(), NEED_PEOPLE)
            transaction.set_rollback(True)
        with self.subTest("مهمة مغلقة لا يُعدَّل فريقها"), transaction.atomic():
            Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.COMPLETED)
            self.assertSubmitRefused(self.draft(), NEED_PEOPLE)
            transaction.set_rollback(True)
        with self.subTest("المنشئ هو المعتمد الوحيد"):
            self.assertSubmitRefused(self.draft(created_by=self.director), NEED_PEOPLE, self.director)
        with self.subTest("أعدّه في إرسال سابق"):
            User.objects.filter(pk=self.deputy.pk).update(is_active=True)
            report = self.send_back(self.submit(self.draft()))
            User.objects.filter(pk=self.deputy.pk).update(is_active=False)
            self.assertSubmitRefused(report, NEED_PEOPLE)
            self.leave(self.director)
            self.assertSubmitRefused(report, NEED_PEOPLE)


class MigrationTests(TransactionTestCase):
    def test_reports_under_review_get_their_creator(self):
        def migrate(name):
            MigrationExecutor(connection).migrate([("reports", name)])

        self.addCleanup(lambda: MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes()))
        creator, member = make_user("creator", "auditor"), make_user("member", "auditor")
        engagement = Engagement.objects.create(
            engagement_year=2026, sequence=1, quarter="q4", is_unscheduled=True, commission_ref="تكليف",
            division=Division.CONTROL, title_ar="مهمة", engagement_type="technical", audit_method="desk", lead_supervisor=creator,
            linked_entity=AuditableEntity.objects.create(name_ar="جهة", entity_type=EntityType.values[0]),
        )
        EngagementMember.objects.create(engagement=engagement, user=member)
        reports = {}
        for number, state in enumerate(ReportState.values, start=1):
            reports[state] = PeriodicReport.objects.create(
                report_type=ReportType.ENGAGEMENT_RESULTS, engagement=engagement, period_year=2026, report_number=number, created_by=creator
            )
            PeriodicReport.objects.filter(pk=reports[state].pk).update(state=state)
        for _round in range(2):  # إلى الأمام، ثم رجوعاً وإلى الأمام
            migrate("0010_report_submitted_by")
            self.assertNotIn("reports_reportpreparer", connection.introspection.table_names())
            migrate("0011_report_preparers")
            self.assertEqual(
                list(ReportPreparer.objects.values_list("report_id", "user_id", "position")),
                [(reports[ReportState.UNDER_REVIEW].pk, creator.pk, 1)],
            )


class SerializedReportTestCase(TransactionTestCase):
    """تقرير مسودة لمهمة عضوها منشئه، وعمليتان باتصالين تتتابعان على قفل المهمة. لـPostgreSQL."""

    def setUp(self):
        call_command("seed_roles")
        self.director, self.supervisor = make_user("director", "head"), make_user("supervisor", "supervisor")
        self.creator = make_user("creator", "auditor")
        self.entity = AuditableEntity.objects.create(name_ar="جهة", entity_type=EntityType.values[0])

    def make_report(self, number, **fields):
        engagement = Engagement.objects.create(
            engagement_year=2026, sequence=number, quarter="q4", is_unscheduled=True, commission_ref="تكليف",
            division=Division.CONTROL, title_ar="مهمة", engagement_type="technical", audit_method="desk",
            linked_entity=self.entity, lead_supervisor=self.director,
        )
        EngagementMember.objects.create(engagement=engagement, user=self.creator)
        report = PeriodicReport(
            report_type=ReportType.ENGAGEMENT_RESULTS, engagement=engagement, period_year=2026, report_number=number, created_by=self.creator,
            **{**REPORT_DETAILS, **fields},
        )
        if report.template_family == LEGACY_TEMPLATE:
            PeriodicReport.objects.bulk_create([report])  # معتمد قبل الترقية: لا يكتبه save() بعدها
        else:
            report.save()
        return report

    def call(self, view, actor, *args, **data):
        request = RequestFactory().post("/", data)
        request.user = User.objects.get(pk=actor.pk)
        request._messages = CookieStorage(request)
        view(request, *args)

    def submitting(self, report):
        return lambda: self.call(report_views.report_submit_review, self.creator, report.pk)

    def one_after_the_other(self, module, first, second, second_is="ok"):
        """يتوقف الأول عند حدثه حتى ينتظر الثاني قفله: لو لم يشتركا في القفل لما انتظر."""
        real_record, holding = module.record, Event()

        def record_once_the_other_waits(*args, **kwargs):
            if not holding.is_set():  # حدث الأول وحده؛ وقد يكون الثاني من الوحدة نفسها
                holding.set()
                wait_until_blocked()
            return real_record(*args, **kwargs)

        def wait_then_second():
            self.assertTrue(holding.wait(10))
            second()

        with mock.patch.object(module, "record", side_effect=record_once_the_other_waits):
            self.assertEqual(race(first, wait_then_second, refused=(ValidationError, PermissionDenied)), ["ok", second_is])


@skipUnless(connection.vendor == "postgresql", "يتطلب قفل الصفوف في PostgreSQL")
class ConcurrencyTests(SerializedReportTestCase):
    """تعديل الفريق والإرسال يتتابعان على قفل المهمة: المُعدّون والمسار من الفريق نفسه."""

    def assigning(self, report, user):
        return lambda: self.call(
            engagement_views.member_assign, self.director, report.engagement_id, user=str(user.pk), role_in_team=MEMBER
        )

    def state_and_rows(self, report):
        report.refresh_from_db()
        return report.state, {row.user_id: row.position for row in ReportPreparer.objects.filter(report=report)}

    def test_team_change_against_submit(self):
        added = make_user("added", "auditor")
        with self.subTest("العضو أُضيف أولاً فهو من المُعدّين"):
            report = self.make_report(1)
            self.one_after_the_other(engagement_views, self.assigning(report, added), self.submitting(report))
            self.assertEqual(self.state_and_rows(report), (ReportState.UNDER_REVIEW, {self.creator.pk: 1, added.pk: 2}))
        with self.subTest("أُرسل أولاً فالعضو ليس منهم"):
            report = self.make_report(2)
            self.one_after_the_other(report_views, self.submitting(report), self.assigning(report, added))
            self.assertEqual(self.state_and_rows(report), (ReportState.UNDER_REVIEW, {self.creator.pk: 1}))
            self.assertEqual(report.engagement.members.count(), 2)
        with self.subTest("المعتمد الوحيد أُضيف أولاً فيُرفض الإرسال"):
            report = self.make_report(3)
            self.one_after_the_other(engagement_views, self.assigning(report, self.director), self.submitting(report))
            self.assertEqual(self.state_and_rows(report), (ReportState.DRAFT, {}))
        with self.subTest("بلا ترتيب مفروض: لا تجمّد، والصفوف هي الفريق أو ما قبله"):
            for number in range(4, 9):
                report = self.make_report(number)
                self.assertEqual(race(self.assigning(report, added), self.submitting(report)), ["ok", "ok"])
                state, rows = self.state_and_rows(report)
                self.assertEqual(state, ReportState.UNDER_REVIEW)
                self.assertIn(rows, ({self.creator.pk: 1}, {self.creator.pk: 1, added.pk: 2}))
