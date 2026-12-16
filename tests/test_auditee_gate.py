from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.engagements.models import Engagement
from apps.engagements.models import next_sequence
from apps.findings.models import Finding, RootCauseCategory
from apps.findings.models import Impact
from apps.findings.models import Likelihood
from apps.findings.models import Recommendation
from apps.findings.models import RiskCategory
from apps.findings.models import Source
from apps.findings.models import Status
from apps.auditlog.models import AuditEvent
from apps.planning.models import PlanItem

from tests.base import make_user
from tests.test_responses_views import ResponseCycleSetup
from tests.test_responses_views import _login


class AuditeeGateSetup(ResponseCycleSetup):
    def _create_engagement(self, entity, title_ar):
        item = PlanItem.objects.create(
            annual_plan=self.engagement.plan_item.annual_plan,
            sequence=2,
            activity_name=title_ar,
            quarter="q3",
            linked_entity=entity,
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=self.reference,
            planned_hours=80,
            created_by=self.head,
            updated_by=self.head,
        )
        return Engagement.objects.create(
            engagement_year=2026,
            sequence=next_sequence(2026),
            quarter="q3",
            plan_item=item,
            division="financial_audit",
            title_ar=title_ar,
            linked_entity=entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=80,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )

    def _create_finding(self, engagement, title_ar="ملاحظة اختبار للبوابة"):
        finding = Finding.objects.create(
            engagement=engagement,
            title_ar=title_ar,
            finding_type="design_deficiency",
            likelihood=Likelihood.LIKELY,
            impact=Impact.HIGH,
            source=Source.INTERNAL_AUDIT,
            risk_category=RiskCategory.INFOSEC,
            cause="سبب اختبار.",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            effect="أثر اختبار.",
            statement="نص ملاحظة اختبار.",
            recommendation_summary="توصية اختبار.",
            prepared_by=self.auditor,
        )
        Recommendation.objects.create(
            finding=finding,
            title_ar="توصية اختبار",
            text_ar="يُوصى بمعالجة ملاحظة الاختبار.",
        )
        return finding

    def _approve(self, finding):
        finding.submitted_at = timezone.now()
        finding.submitted_by = self.supervisor
        finding.status = Status.APPROVED
        finding.approved_by = self.supervisor
        finding.save()
        return finding

    def _to_sent(self, finding):
        self._approve(finding)
        finding.status = Status.SENT_TO_AUDITEE
        finding.sent_to_auditee_at = timezone.now()
        finding.response_deadline = timezone.now() + timedelta(days=3)
        finding.save()
        return finding


class MyFindingsGateTests(AuditeeGateSetup):
    def test_auditee_sees_only_own_sent_and_later_findings(self):
        draft = self._create_finding(self.engagement, "مسودة لكياني")
        approved = self._approve(self._create_finding(self.engagement, "معتمدة لكياني"))
        other_engagement = self._create_engagement(self.other_entity, "مهمة الكيان الآخر")
        other_finding = self._to_sent(self._create_finding(other_engagement, "ملاحظة الكيان الآخر"))
        _login(self.client, "auditee1")
        response = self.client.get(reverse("responses:my_findings"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.finding.finding_number)
        self.assertNotContains(response, draft.finding_number)
        self.assertNotContains(response, other_finding.finding_number)
        self.assertNotIn(draft, response.context["findings"])
        self.assertNotIn(approved, response.context["findings"])

    def test_my_findings_forbidden_for_audit_team(self):
        _login(self.client, "auditor1")
        response = self.client.get(reverse("responses:my_findings"))
        self.assertEqual(response.status_code, 403)
        _login(self.client, "planner")
        response = self.client.get(reverse("responses:my_findings"))
        self.assertEqual(response.status_code, 403)

    def test_nav_link_visible_only_for_auditee(self):
        _login(self.client, "auditee1")
        response = self.client.get(reverse("responses:my_findings"))
        self.assertContains(response, "ملاحظات جهتي")
        _login(self.client, "planner")
        response = self.client.get(reverse("findings:finding_detail", args=[self.finding.pk]))
        self.assertNotContains(response, "ملاحظات جهتي")


class AuditeeFindingDetailGateTests(AuditeeGateSetup):
    def test_first_view_moves_sent_to_awaiting(self):
        _login(self.client, "auditee1")
        response = self.client.get(
            reverse("responses:auditee_finding_detail", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.SENT_TO_AUDITEE)
        self.client.post(reverse("responses:response_window_open", args=[self.finding.pk]))
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)

    def test_detail_404_for_draft_and_approved_of_own_entity(self):
        draft = self._create_finding(self.engagement)
        approved = self._approve(self._create_finding(self.engagement))
        _login(self.client, "auditee1")
        response = self.client.get(reverse("responses:auditee_finding_detail", args=[draft.pk]))
        self.assertEqual(response.status_code, 404)
        response = self.client.get(reverse("responses:auditee_finding_detail", args=[approved.pk]))
        self.assertEqual(response.status_code, 404)

    def test_detail_404_for_other_entity_finding(self):
        other_engagement = self._create_engagement(self.other_entity, "مهمة الكيان الآخر")
        other_finding = self._to_sent(self._create_finding(other_engagement))
        _login(self.client, "auditee1")
        response = self.client.get(
            reverse("responses:auditee_finding_detail", args=[other_finding.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_detail_403_for_auditor(self):
        self._to_sent(self._create_finding(self.engagement))
        _login(self.client, "auditor1")
        response = self.client.get(
            reverse("responses:auditee_finding_detail", args=[self.finding.pk])
        )
        self.assertEqual(response.status_code, 403)

    def test_respond_form_visible_then_hidden_after_submission(self):
        _login(self.client, "auditee1")
        detail_url = reverse("responses:auditee_finding_detail", args=[self.finding.pk])
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "فتح نافذة الرد وبدء احتساب المهلة")
        self.client.post(reverse("responses:response_window_open", args=[self.finding.pk]))
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تقديم الرد بنسخة مرقمة")
        self.finding.refresh_from_db()
        submit = self.client.post(
            reverse("responses:response_create", args=[self.finding.pk]),
            self._respond_data(),
        )
        self.assertEqual(submit.status_code, 302)
        self.assertTrue(submit["Location"].endswith(detail_url))
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "تقديم الرد بنسخة مرقمة")
        self.assertContains(response, "v1")

    def test_clarification_cycle_shows_v2_and_auditor_comment(self):
        self._await()
        self._submit_response()
        _login(self.client, "planner")
        review = self.client.post(
            reverse("responses:response_review", args=[
                self.finding.management_responses.get(version=1).pk
            ]),
            {"decision": "clarification_requested", "comment": "يرجى توضيح خطة التحديث."},
        )
        self.assertEqual(review.status_code, 302)
        _login(self.client, "auditee1")
        detail_url = reverse("responses:auditee_finding_detail", args=[self.finding.pk])
        response = self.client.get(detail_url)
        self.assertContains(response, "طلب استيضاح")
        self.assertContains(response, "يرجى توضيح خطة التحديث.")
        submit = self.client.post(
            reverse("responses:response_create", args=[self.finding.pk]),
            self._respond_data(processing_plan="خطة محدَّثة بعد الاستيضاح."),
        )
        self.assertEqual(submit.status_code, 302)
        response = self.client.get(detail_url)
        self.assertContains(response, "v2")
        self.assertContains(response, "خطة محدَّثة بعد الاستيضاح.")

    def test_auditee_blocked_from_team_finding_views(self):
        _login(self.client, "auditee1")
        response = self.client.get(reverse("findings:finding_edit", args=[self.finding.pk]))
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            reverse("findings:recommendation_create", args=[self.finding.pk]), {}
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            reverse("findings:finding_materiality", args=[self.finding.pk]), {}
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            reverse("findings:finding_tolerance", args=[self.finding.pk]), {}
        )
        self.assertEqual(response.status_code, 403)


class ResponseCancelGateTests(AuditeeGateSetup):
    def _pending_response(self):
        self._await()
        self._submit_response()
        return self.finding.management_responses.get(version=1)

    def test_cancel_success_records_event_and_allows_v2(self):
        response = self._pending_response()
        _login(self.client, "auditee1")
        detail_url = reverse("responses:auditee_finding_detail", args=[self.finding.pk])
        cancel = self.client.post(reverse("responses:response_cancel", args=[response.pk]))
        self.assertEqual(cancel.status_code, 302)
        self.assertTrue(cancel["Location"].endswith(detail_url))
        response.refresh_from_db()
        self.assertTrue(response.is_deleted)
        self.assertEqual(response.deleted_by, self.auditee)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)
        event = self.assertInAuditLog("response_deleted", username="auditee1")
        self.assertEqual(event.detail["from_status"], Status.RESPONDED)
        self.assertEqual(event.detail["to_status"], Status.AWAITING_RESPONSE)
        page = self.client.get(detail_url)
        self.assertContains(page, "تقديم الرد بنسخة مرقمة")
        resubmit = self.client.post(
            reverse("responses:response_create", args=[self.finding.pk]),
            self._respond_data(processing_plan="خطة معاد تقديمها بعد الإلغاء."),
        )
        self.assertEqual(resubmit.status_code, 302)
        self.assertTrue(self.finding.management_responses.filter(version=2).exists())

    def test_cancel_rejected_after_review_decision(self):
        response = self._pending_response()
        _login(self.client, "planner")
        review = self.client.post(
            reverse("responses:response_review", args=[response.pk]),
            {"decision": "clarification_requested", "comment": "يُرجى توضيح الخطة."},
        )
        self.assertEqual(review.status_code, 302)
        _login(self.client, "auditee1")
        cancel = self.client.post(reverse("responses:response_cancel", args=[response.pk]))
        self.assertEqual(cancel.status_code, 302)
        response.refresh_from_db()
        self.assertFalse(response.is_deleted)
        self.assertFalse(AuditEvent.objects.filter(event_code="response_deleted").exists())

    def test_cancel_403_for_other_auditee_same_entity(self):
        response = self._pending_response()
        make_user("auditee1b", "auditee", entity=self.entity)
        _login(self.client, "auditee1b")
        cancel = self.client.post(reverse("responses:response_cancel", args=[response.pk]))
        self.assertEqual(cancel.status_code, 403)
        response.refresh_from_db()
        self.assertFalse(response.is_deleted)
        self.assertFalse(AuditEvent.objects.filter(event_code="response_deleted").exists())

    def test_cancel_rejected_after_deadline(self):
        response = self._pending_response()
        Finding.objects.filter(pk=self.finding.pk).update(
            response_deadline=timezone.now() - timedelta(days=1)
        )
        _login(self.client, "auditee1")
        cancel = self.client.post(reverse("responses:response_cancel", args=[response.pk]))
        self.assertEqual(cancel.status_code, 302)
        response.refresh_from_db()
        self.assertFalse(response.is_deleted)
        self.assertFalse(AuditEvent.objects.filter(event_code="response_deleted").exists())

    def test_cancel_get_method_not_allowed(self):
        response = self._pending_response()
        _login(self.client, "auditee1")
        result = self.client.get(reverse("responses:response_cancel", args=[response.pk]))
        self.assertEqual(result.status_code, 405)
        response.refresh_from_db()
        self.assertFalse(response.is_deleted)

    def test_cancel_button_visible_for_owner_only_before_deadline(self):
        response = self._pending_response()
        _login(self.client, "auditee1")
        page = self.client.get(
            reverse("responses:auditee_finding_detail", args=[self.finding.pk])
        )
        self.assertContains(page, "إلغاء الرد")
        make_user("auditee1b", "auditee", entity=self.entity)
        _login(self.client, "auditee1b")
        other_page = self.client.get(
            reverse("responses:auditee_finding_detail", args=[self.finding.pk])
        )
        self.assertNotContains(other_page, "إلغاء الرد")

    def test_response_window_opened_recorded_on_explicit_post(self):
        _login(self.client, "auditee1")
        self.client.get(reverse("responses:auditee_finding_detail", args=[self.finding.pk]))
        self.assertFalse(AuditEvent.objects.filter(event_code="response_window_opened").exists())
        self.client.post(reverse("responses:response_window_open", args=[self.finding.pk]))
        event = self.assertInAuditLog("response_window_opened", username="auditee1")
        self.assertEqual(event.detail["from_status"], Status.SENT_TO_AUDITEE)
        self.assertEqual(event.detail["to_status"], Status.AWAITING_RESPONSE)
