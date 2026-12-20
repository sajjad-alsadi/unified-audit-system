"""ع-13: قرار مراجعة الرد مقيّد بموقف عميل التدقيق (PRD 4.2.1).

- رد «موافقة»: قبول (← قيد المعالجة) أو طلب استيضاح؛ لا «إبقاء مع تسجيل الاعتراض» الذي يغلقها متجاوزاً المتابعة.
- رد «اعتراض»: إبقاء مع تسجيل الاعتراض أو طلب استيضاح؛ لا «قبول» يضعها قيد المعالجة بلا خطة ولا تاريخ.
"""
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.findings.models import Status
from apps.responses.forms import ResponseReviewForm
from apps.responses.models import ManagementResponse, ReviewDecision, Stance
from tests.base import BaseUserTestCase
from tests.test_responses_views import ResponseCycleFixtureMixin, _login

OBJECTION = "المصفوفة مُحدَثة فعلياً وفق محضر لجنة 2026-01."


class ReviewStanceSetup(ResponseCycleFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self._setup_cycle()

    def _submitted(self, stance):
        self._await()
        if stance == Stance.OBJECT:
            self._submit_response(stance="object", objection_justification=OBJECTION)
        else:
            self._submit_response()
        return ManagementResponse.objects.get(finding=self.finding)

    def _review(self, response_obj, decision, comment="تعليق المراجعة."):
        _login(self.client, "planner")
        return self.client.post(
            reverse("responses:response_review", args=[response_obj.pk]),
            {"decision": decision, "comment": comment},
        )

    def _assert_unchanged(self, response_obj):
        response_obj.refresh_from_db()
        self.finding.refresh_from_db()
        self.assertIsNone(response_obj.review_decision)
        self.assertIsNone(response_obj.reviewed_by)
        self.assertEqual(self.finding.status, Status.RESPONDED)
        self.assertIsNone(self.finding.closed_at)
        self.assertFalse(
            AuditEvent.objects.filter(
                event_code__in=["response_accepted", "response_objection_kept"]
            ).exists()
        )


class InvalidCombinationTests(ReviewStanceSetup):
    def test_objection_kept_on_agree_stance_rejected(self):
        response_obj = self._submitted(Stance.AGREE)
        response = self._review(response_obj, ReviewDecision.OBJECTION_KEPT)
        self.assertEqual(response.status_code, 302)
        self._assert_unchanged(response_obj)

    def test_accepted_on_object_stance_rejected(self):
        response_obj = self._submitted(Stance.OBJECT)
        response = self._review(response_obj, ReviewDecision.ACCEPTED)
        self.assertEqual(response.status_code, 302)
        self._assert_unchanged(response_obj)


class ValidCombinationTests(ReviewStanceSetup):
    def test_accepted_on_agree_moves_to_in_treatment(self):
        response_obj = self._submitted(Stance.AGREE)
        self._review(response_obj, ReviewDecision.ACCEPTED)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.IN_TREATMENT)

    def test_objection_kept_on_object_closes(self):
        response_obj = self._submitted(Stance.OBJECT)
        self._review(response_obj, ReviewDecision.OBJECTION_KEPT)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.CLOSED)

    def _assert_clarification(self, stance):
        response_obj = self._submitted(stance)
        self._review(response_obj, ReviewDecision.CLARIFICATION_REQUESTED, comment="يرجى التوضيح.")
        response_obj.refresh_from_db()
        self.finding.refresh_from_db()
        self.assertEqual(response_obj.review_decision, ReviewDecision.CLARIFICATION_REQUESTED)
        self.assertEqual(self.finding.status, Status.AWAITING_RESPONSE)

    def test_clarification_allowed_on_agree(self):
        self._assert_clarification(Stance.AGREE)

    def test_clarification_allowed_on_object(self):
        self._assert_clarification(Stance.OBJECT)


class FormAndModelGuardTests(ReviewStanceSetup):
    def test_form_offers_only_stance_decisions(self):
        agree = {value for value, _ in ResponseReviewForm(stance=Stance.AGREE).fields["decision"].choices}
        objection = {value for value, _ in ResponseReviewForm(stance=Stance.OBJECT).fields["decision"].choices}
        self.assertEqual(agree, {ReviewDecision.ACCEPTED, ReviewDecision.CLARIFICATION_REQUESTED})
        self.assertEqual(objection, {ReviewDecision.OBJECTION_KEPT, ReviewDecision.CLARIFICATION_REQUESTED})

    def test_form_rejects_mismatched_decision(self):
        form = ResponseReviewForm({"decision": ReviewDecision.OBJECTION_KEPT, "comment": ""}, stance=Stance.AGREE)
        self.assertFalse(form.is_valid())
        self.assertIn("decision", form.errors)

    def test_model_record_review_rejects_mismatched_decision(self):
        response_obj = self._submitted(Stance.AGREE)
        with self.assertRaises(ValidationError):
            response_obj.record_review(self.supervisor, ReviewDecision.OBJECTION_KEPT, "")
        response_obj.refresh_from_db()
        self.assertIsNone(response_obj.review_decision)

    def test_detail_page_review_form_limited_to_stance(self):
        self._submitted(Stance.AGREE)
        _login(self.client, "planner")
        page = self.client.get(reverse("findings:finding_detail", args=[self.finding.pk]))
        choices = {value for value, _ in page.context["review_form"].fields["decision"].choices}
        self.assertNotIn(ReviewDecision.OBJECTION_KEPT, choices)
