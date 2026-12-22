import io
import re

from datetime import date
from datetime import timedelta

from django.core.exceptions import ValidationError
import openpyxl

from django.urls import reverse
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.engagements.models import Engagement
from apps.engagements.models import EngagementMember
from apps.engagements.models import next_sequence
from apps.findings.models import Finding, RootCauseCategory
from apps.findings.models import FollowupRound
from apps.findings.models import FollowupRoundStatus
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.findings.models import Status
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    client.logout()
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class FollowupSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.supervisor = make_user("planner", "supervisor")
        self.auditor = make_user("auditor1", "auditor")
        self.auditor_out = make_user("auditor2", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.sysadmin = make_user("sysroot", "sysadmin")
        self.entity = AuditableEntity.objects.create(
            name_ar="قسم تقنية المعلومات", entity_type="department"
        )
        self.other_entity = AuditableEntity.objects.create(
            name_ar="شعبة التسويات", entity_type="department"
        )
        self.reference = MandatoryReference.objects.get(code="iso_27001")
        plan = AnnualPlan.objects.create(
            year=2026, title_ar="الخطة السنوية", created_by=self.head
        )
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=self.entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=120,
            created_by=self.head,
            updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تدقيق حوكمة تقنية المعلومات",
            linked_entity=self.entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        EngagementMember.objects.create(engagement=self.engagement, user=self.supervisor)
        self.finding = self.create_finding()
        self.recommendation = self.create_recommendation(self.finding)

    def create_finding(self, **overrides):
        params = dict(
            engagement=self.engagement,
            title_ar="غياب مصفوفة صلاحيات مُحدَّثة",
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="لم تُحدَّث المصفوفة منذ عامين.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="وصول غير مُصرَّح به إلى الأنظمة الحساسة.",
            statement="لا توجد مصفوفة صلاحيات معتمدة ومُحدَّثة.",
            recommendation_summary="تحديث المصفوفة واعتمادها سنوياً.",
            prepared_by=self.auditor,
        )
        params.update(overrides)
        return Finding.objects.create(**params)

    def create_recommendation(self, finding, **overrides):
        params = dict(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يُوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
        )
        params.update(overrides)
        return Recommendation.objects.create(**params)

    def _approve(self, finding=None):
        finding = finding or self.finding
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.supervisor
        finding.status = Status.APPROVED
        finding.approved_by = self.supervisor
        finding.save()
        return finding

    def _to_in_treatment(self, finding=None):
        finding = finding or self.finding
        self._approve(finding)
        for status in (
            Status.SENT_TO_AUDITEE,
            Status.AWAITING_RESPONSE,
            Status.RESPONDED,
            Status.IN_TREATMENT,
        ):
            finding.status = status
            if status == Status.SENT_TO_AUDITEE:
                finding.sent_to_auditee_at = timezone.now()
                finding.response_deadline = timezone.now() + timedelta(days=3)
            finding.save()
        return finding

    def _make_round(self, recommendation=None, user=None, **overrides):
        params = dict(
            recommendation=recommendation or self.recommendation,
            status=FollowupRoundStatus.IN_PROGRESS,
            created_by=user or self.head,
        )
        params.update(overrides)
        return FollowupRound.objects.create(**params)


class FollowupRoundModelTests(FollowupSetup):
    def test_round_number_increments_per_recommendation(self):
        self._to_in_treatment()
        first = self._make_round()
        second = self._make_round()
        self.assertEqual(first.round_number, 1)
        self.assertEqual(second.round_number, 2)

    def test_round_number_independent_across_recommendations(self):
        self._to_in_treatment()
        other = self.create_recommendation(self.finding, title_ar="توصية ثانية")
        first_a = self._make_round(self.recommendation)
        first_b = self._make_round(other)
        self.assertEqual(first_a.round_number, 1)
        self.assertEqual(first_b.round_number, 1)

    def test_round_is_immutable_after_creation(self):
        self._to_in_treatment()
        followup_round = self._make_round()
        followup_round.status = FollowupRoundStatus.COMPLETED
        with self.assertRaises(ValidationError):
            followup_round.save()

    def test_round_delete_is_forbidden(self):
        self._to_in_treatment()
        followup_round = self._make_round()
        with self.assertRaises(ValidationError):
            followup_round.delete()

    def test_cancel_is_logical_only(self):
        self._to_in_treatment()
        followup_round = self._make_round()
        followup_round.cancel(self.head)
        followup_round.refresh_from_db()
        self.assertTrue(followup_round.is_deleted)
        self.assertEqual(followup_round.deleted_by, self.head)
        self.assertIsNotNone(followup_round.deleted_at)
        self.assertEqual(FollowupRound.objects.filter(is_deleted=False).count(), 0)

    def test_cancel_twice_rejected(self):
        self._to_in_treatment()
        followup_round = self._make_round()
        followup_round.cancel(self.head)
        with self.assertRaises(ValidationError):
            followup_round.cancel(self.head)

    def test_new_round_reuses_number_after_cancellation(self):
        self._to_in_treatment()
        followup_round = self._make_round()
        followup_round.cancel(self.head)
        replacement = self._make_round()
        self.assertEqual(replacement.round_number, 1)

    def test_completed_requires_progress_notes(self):
        self._to_in_treatment()
        with self.assertRaises(ValidationError):
            self._make_round(status=FollowupRoundStatus.COMPLETED)

    def test_not_done_requires_progress_notes(self):
        self._to_in_treatment()
        with self.assertRaises(ValidationError):
            self._make_round(status=FollowupRoundStatus.NOT_DONE)

    def test_in_progress_without_notes_allowed(self):
        self._to_in_treatment()
        followup_round = self._make_round()
        self.assertEqual(followup_round.status, FollowupRoundStatus.IN_PROGRESS)

    def test_round_on_draft_finding_rejected(self):
        with self.assertRaises(ValidationError):
            self._make_round()

    def test_round_on_approved_finding_rejected(self):
        self._approve()
        with self.assertRaises(ValidationError):
            self._make_round()

    def test_round_on_closed_finding_rejected(self):
        self._to_in_treatment()
        self._make_round()
        self.finding.status = Status.CLOSED
        self.finding.save()
        with self.assertRaises(ValidationError):
            self._make_round()

    def test_round_on_sent_to_auditee_allowed(self):
        self._approve()
        self.finding.status = Status.SENT_TO_AUDITEE
        self.finding.sent_to_auditee_at = timezone.now()
        self.finding.save()
        followup_round = self._make_round()
        self.assertEqual(followup_round.round_number, 1)


class ClosureConstraintTests(FollowupSetup):
    def test_close_in_treatment_without_round_rejected(self):
        self._to_in_treatment()
        self.finding.status = Status.CLOSED
        with self.assertRaises(ValidationError):
            self.finding.save()

    def test_close_in_treatment_with_round_for_every_recommendation(self):
        self._to_in_treatment()
        self._make_round()
        self.finding.status = Status.CLOSED
        self.finding.save()
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.CLOSED)
        self.assertIsNotNone(self.finding.closed_at)
        self.recommendation.refresh_from_db()
        self.assertEqual(self.recommendation.status, Status.CLOSED)

    def test_close_in_treatment_blocked_while_one_recommendation_lacks_round(self):
        self._to_in_treatment()
        self._make_round()
        self.create_recommendation(self.finding, title_ar="توصية ثانية")
        self.finding.status = Status.CLOSED
        with self.assertRaises(ValidationError):
            self.finding.save()

    def test_cancelled_round_does_not_satisfy_closure(self):
        self._to_in_treatment()
        followup_round = self._make_round()
        followup_round.cancel(self.head)
        self.finding.status = Status.CLOSED
        with self.assertRaises(ValidationError):
            self.finding.save()

    def test_objection_kept_closure_path_exempt(self):
        self._approve()
        self.finding.status = Status.SENT_TO_AUDITEE
        self.finding.sent_to_auditee_at = timezone.now()
        self.finding.save()
        self.finding.status = Status.AWAITING_RESPONSE
        self.finding.save()
        self.finding.status = Status.RESPONDED
        self.finding.save()
        self.finding.status = Status.CLOSED
        self.finding.save()
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.CLOSED)


class RepeatFindingTests(FollowupSetup):
    def _prepare_previous(self):
        previous = self.create_finding(title_ar="ملاحظة سابقة مطابقة")
        self.create_recommendation(previous, title_ar="توصية سابقة")
        previous.submitted_at = timezone.now()
        previous.submitted_by = self.supervisor
        previous.status = Status.APPROVED
        previous.approved_by = self.supervisor
        previous.save()
        return previous

    def test_is_repeat_requires_previous_finding(self):
        self.finding.is_repeat = True
        with self.assertRaises(ValidationError):
            self.finding.save()

    def test_previous_finding_requires_is_repeat(self):
        previous = self._prepare_previous()
        self.finding.previous_finding = previous
        with self.assertRaises(ValidationError):
            self.finding.save()

    def test_self_reference_rejected(self):
        previous = self._prepare_previous()
        previous.is_repeat = True
        previous.previous_finding = previous
        with self.assertRaises(ValidationError):
            previous.save()

    def test_draft_previous_rejected(self):
        draft = self.create_finding(title_ar="مسودة")
        self.finding.is_repeat = True
        self.finding.previous_finding = draft
        with self.assertRaises(ValidationError):
            self.finding.save()

    def test_deleted_previous_rejected(self):
        previous = self._prepare_previous()
        previous.is_deleted = True
        previous.save(update_fields=["is_deleted"])
        self.finding.is_repeat = True
        self.finding.previous_finding = previous
        with self.assertRaises(ValidationError):
            self.finding.save()

    def test_repeat_chain_rejected(self):
        previous = self._prepare_previous()
        previous.is_repeat = True
        previous.previous_finding = self._prepare_previous()
        previous.save()
        self.finding.is_repeat = True
        self.finding.previous_finding = previous
        with self.assertRaises(ValidationError):
            self.finding.save()

    def test_valid_repeat_marking(self):
        previous = self._prepare_previous()
        self.finding.is_repeat = True
        self.finding.previous_finding = previous
        self.finding.save()
        self.finding.refresh_from_db()
        self.assertTrue(self.finding.is_repeat)
        self.assertEqual(self.finding.previous_finding, previous)

    def test_repeat_fields_frozen_after_closure(self):
        previous = self._prepare_previous()
        self._to_in_treatment()
        self._make_round()
        self.finding.status = Status.CLOSED
        self.finding.save()
        self.finding.is_repeat = True
        self.finding.previous_finding = previous
        with self.assertRaises(ValidationError):
            self.finding.save()


class ClosureDueDateTests(FollowupSetup):
    def test_draft_has_no_due_date(self):
        self.assertIsNone(self.finding.closure_due_date)
        self.assertFalse(self.finding.is_overdue)

    def test_due_date_set_on_approval_30_days_for_high(self):
        self._approve()
        self.assertEqual(self.finding.standard_closure_days, 30)
        self.assertEqual(
            self.finding.closure_due_date,
            self.finding.approved_at.date() + timedelta(days=30),
        )

    def test_due_date_60_days_for_medium(self):
        finding = self.create_finding(
            title_ar="ملاحظة متوسطة", impact=Impact.MINOR
        )
        self.create_recommendation(finding, title_ar="توصية")
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.supervisor
        finding.status = Status.APPROVED
        finding.approved_by = self.supervisor
        finding.save()
        self.assertEqual(finding.standard_closure_days, 60)
        self.assertEqual(
            finding.closure_due_date,
            finding.approved_at.date() + timedelta(days=60),
        )

    def test_due_date_90_days_for_low(self):
        finding = self.create_finding(
            title_ar="ملاحظة منخفضة",
            likelihood=Likelihood.RARE,
            impact=Impact.NEGLIGIBLE,
        )
        self.create_recommendation(finding, title_ar="توصية")
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.supervisor
        finding.status = Status.APPROVED
        finding.approved_by = self.supervisor
        finding.save()
        self.assertEqual(finding.standard_closure_days, 90)

    def test_severity_change_recomputes_due_date(self):
        self._approve()
        old_due = self.finding.closure_due_date
        self.finding.impact = Impact.MINOR
        self.finding.materiality_override_reason = "قرار موثق بإبقاء وسم الجوهرية"
        self.finding.materiality_overridden_by = self.supervisor
        self.finding.save()
        self.assertEqual(self.finding.severity, "medium")
        self.assertEqual(self.finding.standard_closure_days, 60)
        self.assertEqual(
            self.finding.closure_due_date,
            self.finding.approved_at.date() + timedelta(days=60),
        )
        self.assertNotEqual(self.finding.closure_due_date, old_due)

    def test_is_overdue_true_when_past_due_and_not_closed(self):
        self._approve()
        Finding.objects.filter(pk=self.finding.pk).update(
            closure_due_date=date(2020, 1, 1)
        )
        self.finding.refresh_from_db()
        self.assertTrue(self.finding.is_overdue)

    def test_is_overdue_false_after_closure(self):
        self._to_in_treatment()
        self._make_round()
        self.finding.status = Status.CLOSED
        self.finding.save()
        Finding.objects.filter(pk=self.finding.pk).update(
            closure_due_date=date(2020, 1, 1)
        )
        self.finding.refresh_from_db()
        self.assertFalse(self.finding.is_overdue)

    def test_is_overdue_false_when_future(self):
        self._approve()
        self.assertFalse(self.finding.is_overdue)


class FollowupListViewTests(FollowupSetup):
    def test_list_requires_reports_view_all(self):
        _login(self.client, "sysroot")
        response = self.client.get(reverse("findings:followup_list"))
        self.assertEqual(response.status_code, 403)

    def test_viewer_can_view_list(self):
        _login(self.client, "watcher")
        response = self.client.get(reverse("findings:followup_list"))
        self.assertEqual(response.status_code, 200)

    def test_head_sees_under_followup_tab_by_default(self):
        self._to_in_treatment()
        _login(self.client, "chief")
        response = self.client.get(reverse("findings:followup_list"))
        self.assertContains(response, self.finding.finding_number)

    def test_export_link_preserves_sort_params(self):
        self._to_in_treatment()
        _login(self.client, "chief")
        response = self.client.get(
            reverse("findings:followup_list"), {"sort": "number", "dir": "desc"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "followup/export/?tab=under_followup&amp;sort=number&amp;dir=desc",
        )

    def test_export_link_omits_sort_params_when_absent(self):
        self._to_in_treatment()
        _login(self.client, "chief")
        response = self.client.get(reverse("findings:followup_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "&amp;sort=")

    def test_draft_findings_not_in_under_followup(self):
        _login(self.client, "chief")
        response = self.client.get(reverse("findings:followup_list"))
        self.assertNotContains(response, self.finding.finding_number)

    def test_overdue_tab_lists_only_overdue(self):
        self._to_in_treatment()
        overdue_finding = self.create_finding(title_ar="ملاحظة متأخرة")
        overdue_recommendation = self.create_recommendation(
            overdue_finding, title_ar="توصية متأخرة"
        )
        self._to_in_treatment(overdue_finding)
        Finding.objects.filter(pk=overdue_finding.pk).update(
            closure_due_date=date(2020, 1, 1)
        )
        _login(self.client, "chief")
        response = self.client.get(
            reverse("findings:followup_list"), {"tab": "overdue"}
        )
        self.assertContains(response, overdue_finding.finding_number)
        self.assertNotContains(response, self.finding.finding_number)
        self.assertIsNotNone(overdue_recommendation)

    def test_overdue_flag_is_a_badge_beside_the_due_date(self):
        """العلامة بجانب تاريخها للمتأخرة وحدها، بلا عمود نعم/لا منفصل."""
        self._to_in_treatment()
        late = self.create_finding(title_ar="ملاحظة متأخرة")
        self.create_recommendation(late, title_ar="توصية متأخرة")
        self._to_in_treatment(late)
        Finding.objects.filter(pk=late.pk).update(closure_due_date=date(2020, 1, 1))
        _login(self.client, "chief")
        for prefix, label in (("", "متأخرة"), ("/en", "Overdue")):
            with self.subTest(label=label):
                html = self.client.get(prefix + reverse("findings:followup_list")).content.decode()
                cells = re.findall(r'<td class="col-date".*?</td>', html, re.S)
                self.assertEqual(len(cells), 2)
                flagged = [cell for cell in cells if 'data-variant="destructive"' in cell]
                self.assertEqual(len(flagged), 1)
                self.assertIn("2020/01/01", flagged[0])
                self.assertIn(f">{label}</span>", flagged[0])
                self.assertNotIn(f'data-label="{label}"', html)

    def test_closed_tab_lists_closed(self):
        self._to_in_treatment()
        self._make_round()
        self.finding.status = Status.CLOSED
        self.finding.save()
        _login(self.client, "chief")
        response = self.client.get(reverse("findings:followup_list"), {"tab": "closed"})
        self.assertContains(response, self.finding.finding_number)

    def test_repeat_tab_lists_marked_findings(self):
        previous = self.create_finding(title_ar="سابقة")
        self.create_recommendation(previous, title_ar="توصية سابقة")
        previous.submitted_at = timezone.now()
        previous.submitted_by = self.supervisor
        previous.status = Status.APPROVED
        previous.approved_by = self.supervisor
        previous.save()
        self.finding.is_repeat = True
        self.finding.previous_finding = previous
        self.finding.save()
        _login(self.client, "chief")
        response = self.client.get(reverse("findings:followup_list"), {"tab": "repeat"})
        self.assertContains(response, self.finding.finding_number)

    def test_entity_filter_narrows_rows(self):
        other_engagement = Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q2",
            plan_item=None,
            is_unscheduled=True,
            commission_ref="تكليف خاص",
            division="financial_audit",
            title_ar="مهمة أخرى",
            linked_entity=self.other_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=60,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )
        other_finding = self.create_finding(
            engagement=other_engagement, title_ar="ملاحظة كيان آخر"
        )
        self.create_recommendation(other_finding, title_ar="توصية الكيان الآخر")
        self._to_in_treatment(other_finding)
        _login(self.client, "chief")
        response = self.client.get(
            reverse("findings:followup_list"),
            {"entity": str(self.other_entity.pk)},
        )
        self.assertContains(response, other_finding.finding_number)
        self.assertNotContains(response, self.finding.finding_number)


class FollowupRoundViewTests(FollowupSetup):
    def _create_url(self, recommendation=None):
        return reverse(
            "findings:followup_round_create",
            args=[(recommendation or self.recommendation).pk],
        )

    def test_head_creates_round_with_audit_event(self):
        self._to_in_treatment()
        _login(self.client, "chief")
        response = self.client.post(
            self._create_url(),
            {"status": FollowupRoundStatus.IN_PROGRESS, "progress_notes": ""},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            FollowupRound.objects.filter(is_deleted=False).count(), 1
        )
        self.assertInAuditLog("followup_round_created", username="chief")

    def test_auditor_in_team_creates_round(self):
        self._to_in_treatment()
        _login(self.client, "auditor1")
        response = self.client.post(
            self._create_url(),
            {"status": FollowupRoundStatus.IN_PROGRESS, "progress_notes": ""},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(FollowupRound.objects.filter(is_deleted=False).count(), 1)

    def test_auditor_out_of_team_rejected(self):
        self._to_in_treatment()
        _login(self.client, "auditor2")
        response = self.client.post(
            self._create_url(), {"status": FollowupRoundStatus.IN_PROGRESS}, follow=True
        )
        self.assertEqual(FollowupRound.objects.count(), 0)
        self.assertContains(response, "حصراً")

    def test_viewer_cannot_create_round(self):
        self._to_in_treatment()
        _login(self.client, "watcher")
        response = self.client.post(
            self._create_url(), {"status": FollowupRoundStatus.IN_PROGRESS}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(FollowupRound.objects.count(), 0)

    def test_auditee_cannot_create_round(self):
        self._to_in_treatment()
        make_user("auditee1", "auditee", entity=self.entity)
        _login(self.client, "auditee1")
        response = self.client.post(
            self._create_url(), {"status": FollowupRoundStatus.IN_PROGRESS}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(FollowupRound.objects.count(), 0)

    def test_create_round_on_draft_rejected(self):
        _login(self.client, "chief")
        response = self.client.post(
            self._create_url(), {"status": FollowupRoundStatus.IN_PROGRESS}, follow=True
        )
        self.assertEqual(FollowupRound.objects.count(), 0)
        self.assertContains(response, "لم تُغلق")

    def test_create_completed_without_notes_rejected(self):
        self._to_in_treatment()
        _login(self.client, "chief")
        self.client.post(self._create_url(), {"status": FollowupRoundStatus.COMPLETED})
        self.assertEqual(FollowupRound.objects.count(), 0)

    def test_cancel_round_with_audit_event(self):
        self._to_in_treatment()
        followup_round = self._make_round()
        _login(self.client, "chief")
        response = self.client.post(
            reverse("findings:followup_round_cancel", args=[followup_round.pk])
        )
        self.assertEqual(response.status_code, 302)
        followup_round.refresh_from_db()
        self.assertTrue(followup_round.is_deleted)
        self.assertEqual(followup_round.deleted_by, self.head)
        self.assertInAuditLog("followup_round_cancelled", username="chief")

    def test_cancel_already_cancelled_round_not_found(self):
        self._to_in_treatment()
        followup_round = self._make_round()
        followup_round.cancel(self.head)
        _login(self.client, "chief")
        response = self.client.post(
            reverse("findings:followup_round_cancel", args=[followup_round.pk])
        )
        self.assertEqual(response.status_code, 404)


class FindingRepeatViewTests(FollowupSetup):
    def setUp(self):
        super().setUp()
        self.previous = self.create_finding(title_ar="ملاحظة سابقة مطابقة")
        self.create_recommendation(self.previous, title_ar="توصية سابقة مطابقة")
        self.previous.submitted_at = timezone.now()
        self.previous.submitted_by = self.supervisor
        self.previous.status = Status.APPROVED
        self.previous.approved_by = self.supervisor
        self.previous.save()

    def test_head_marks_repeat_with_audit_event(self):
        _login(self.client, "chief")
        response = self.client.post(
            reverse("findings:finding_repeat_set", args=[self.finding.pk]),
            {"previous_finding": str(self.previous.pk)},
        )
        self.assertEqual(response.status_code, 302)
        self.finding.refresh_from_db()
        self.assertTrue(self.finding.is_repeat)
        self.assertEqual(self.finding.previous_finding, self.previous)
        self.assertInAuditLog("finding_repeat_marked", username="chief")

    def test_repeat_set_rejects_draft_previous(self):
        draft = self.create_finding(title_ar="مسودة مرجعية")
        _login(self.client, "chief")
        response = self.client.post(
            reverse("findings:finding_repeat_set", args=[self.finding.pk]),
            {"previous_finding": str(draft.pk)},
            follow=True,
        )
        self.finding.refresh_from_db()
        self.assertFalse(self.finding.is_repeat)
        self.assertEqual(response.status_code, 200)

    def test_repeat_set_twice_rejected(self):
        self.finding.is_repeat = True
        self.finding.previous_finding = self.previous
        self.finding.save()
        _login(self.client, "chief")
        response = self.client.post(
            reverse("findings:finding_repeat_set", args=[self.finding.pk]),
            {"previous_finding": str(self.previous.pk)},
            follow=True,
        )
        self.assertContains(response, "مسبقاً")

    def test_supervisor_unmarks_repeat_with_audit_event(self):
        self.finding.is_repeat = True
        self.finding.previous_finding = self.previous
        self.finding.save()
        _login(self.client, "planner")
        response = self.client.post(
            reverse("findings:finding_repeat_clear", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.finding.refresh_from_db()
        self.assertFalse(self.finding.is_repeat)
        self.assertIsNone(self.finding.previous_finding)
        self.assertInAuditLog("finding_repeat_unmarked", username="planner")

    def test_repeat_clear_without_mark_rejected(self):
        _login(self.client, "chief")
        response = self.client.post(
            reverse("findings:finding_repeat_clear", args=[self.finding.pk]),
            follow=True,
        )
        self.assertContains(response, "ليست مَعلَّمة")

    def test_viewer_cannot_mark_repeat(self):
        _login(self.client, "watcher")
        response = self.client.post(
            reverse("findings:finding_repeat_set", args=[self.finding.pk]),
            {"previous_finding": str(self.previous.pk)},
        )
        self.assertEqual(response.status_code, 403)
        self.finding.refresh_from_db()
        self.assertFalse(self.finding.is_repeat)


class FollowupDetailTabTests(FollowupSetup):
    def test_detail_shows_followup_section_with_rounds(self):
        self._to_in_treatment()
        self._make_round(
            status=FollowupRoundStatus.COMPLETED,
            progress_notes="أُنجز تحديث المصفوفة واعتُمدت.",
        )
        _login(self.client, "chief")
        response = self.client.get(
            reverse("findings:finding_detail", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "المتابعة")
        self.assertContains(response, "أُنجز تحديث المصفوفة واعتُمدت.")

    def test_detail_hides_round_form_without_permission(self):
        self._to_in_treatment()
        _login(self.client, "watcher")
        response = self.client.get(
            reverse("findings:finding_detail", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "تسجيل جولة متابعة")

    def test_detail_shows_repeat_reference(self):
        previous = self.create_finding(title_ar="ملاحظة سابقة مطابقة")
        self.create_recommendation(previous, title_ar="توصية سابقة")
        previous.submitted_at = timezone.now()
        previous.submitted_by = self.supervisor
        previous.status = Status.APPROVED
        previous.approved_by = self.supervisor
        previous.save()
        self.finding.is_repeat = True
        self.finding.previous_finding = previous
        self.finding.save()
        _login(self.client, "chief")
        response = self.client.get(
            reverse("findings:finding_detail", args=[self.finding.pk])
        )
        self.assertContains(response, "ملاحظة متكررة عن:")


class FollowupI18nTests(FollowupSetup):
    def test_list_renders_in_english(self):
        self._to_in_treatment()
        _login(self.client, "chief")
        response = self.client.get("/en/findings/followup/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Follow-up of findings")
        self.assertContains(response, self.finding.finding_number)

    def test_list_renders_in_arabic(self):
        self._to_in_treatment()
        _login(self.client, "chief")
        response = self.client.get("/findings/followup/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "متابعة الملاحظات")


class FollowupExportViewTests(FollowupSetup):
    def test_export_requires_reports_view_all(self):
        _login(self.client, "sysroot")
        response = self.client.get(reverse("findings:followup_export"))
        self.assertEqual(response.status_code, 403)

    def test_export_contains_tab_findings(self):
        self._to_in_treatment()
        _login(self.client, "chief")
        response = self.client.get(reverse("findings:followup_export"), {"tab": "under_followup"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        workbook = openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content)))
        sheet = workbook.active
        numbers = [row[0].value for row in sheet.iter_rows(min_row=2)]
        self.assertIn(self.finding.finding_number, numbers)

    def test_export_honors_sort_params(self):
        self._to_in_treatment()
        second = self.create_finding(title_ar="ملاحظة ثانية")
        self.create_recommendation(second, title_ar="توصية ثانية")
        self._to_in_treatment(second)
        _login(self.client, "chief")
        response = self.client.get(
            reverse("findings:followup_export"),
            {"tab": "under_followup", "sort": "number", "dir": "desc"},
        )
        self.assertEqual(response.status_code, 200)
        workbook = openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content)))
        numbers = [row[0].value for row in workbook.active.iter_rows(min_row=2)]
        self.assertEqual(numbers, sorted(numbers, reverse=True))
