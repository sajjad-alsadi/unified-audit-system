"""ع-14: مسار إغلاق الملاحظة «قيد المعالجة» بعد التحقق من المعالجة (PRD G4، 9.3).

الإغلاق بصلاحية اعتماد الملاحظات ونطاق كتابة المهمة، على الصف المقفل، مع ملاحظة إغلاق ومرجع دليل
إلزاميين، وحدث التدقيق في المعاملة نفسها، ولا يُغلق كاتب الملاحظة ولا من وثّق جولة المتابعة الأخيرة.
"""
from unittest.mock import patch

from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record as real_record
from apps.findings.models import FollowupRound, FollowupRoundStatus, Status
from tests.base import BaseUserTestCase, make_user
from tests.test_responses_views import ResponseCycleFixtureMixin, _login

CLOSE_DATA = {
    "closing_note": "تحققنا من تحديث مصفوفة الصلاحيات واعتمادها.",
    "evidence_reference": "ورقة العمل WP-12 ومحضر اللجنة 2026-07",
}


class CloseSetup(ResponseCycleFixtureMixin, BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self._setup_cycle()
        self.out_supervisor = make_user("planner_out", "supervisor", division="it_payment_systems")
        self.recommendation = self.finding.recommendations.get()

    def _to_in_treatment(self):
        for status in (Status.AWAITING_RESPONSE, Status.RESPONDED, Status.IN_TREATMENT):
            self.finding.status = status
            self.finding.save()

    def _round(self, user=None, status=FollowupRoundStatus.COMPLETED):
        return FollowupRound.objects.create(
            recommendation=self.recommendation,
            status=status,
            progress_notes="أُنجزت المعالجة وفق الخطة.",
            created_by=user or self.auditor,
        )

    def _close(self, username="planner", data=None):
        _login(self.client, username)
        return self.client.post(
            reverse("findings:finding_close", args=[self.finding.pk]),
            CLOSE_DATA if data is None else data,
        )

    def _assert_not_closed(self, expected_status=Status.IN_TREATMENT):
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, expected_status)
        self.assertIsNone(self.finding.closed_at)
        self.assertFalse(AuditEvent.objects.filter(event_code="finding_closed").exists())


class FindingCloseTests(CloseSetup):
    def test_supervisor_closes_after_verified_treatment(self):
        self._to_in_treatment()
        self._round()
        response = self._close()
        self.assertEqual(response.status_code, 302)
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.CLOSED)
        self.assertIsNotNone(self.finding.closed_at)
        event = AuditEvent.objects.get(event_code="finding_closed")
        self.assertEqual(event.username_snapshot, "planner")
        self.assertEqual(event.detail["from_status"], Status.IN_TREATMENT)
        self.assertEqual(event.detail["to_status"], Status.CLOSED)
        self.assertEqual(event.detail["closing_note"], CLOSE_DATA["closing_note"])
        self.assertEqual(event.detail["evidence_reference"], CLOSE_DATA["evidence_reference"])

    def test_without_approve_permission_forbidden(self):
        self._to_in_treatment()
        self._round(user=self.supervisor)
        response = self._close("auditor1")
        self.assertEqual(response.status_code, 403)
        self._assert_not_closed()

    def test_out_of_scope_supervisor_cannot_close(self):
        self._to_in_treatment()
        self._round()
        response = self._close("planner_out")
        self.assertEqual(response.status_code, 404)
        self._assert_not_closed()

    def test_wrong_state_rejected(self):
        for status in (Status.AWAITING_RESPONSE, Status.RESPONDED):
            self.finding.status = status
            self.finding.save()
        self._close()
        self._assert_not_closed(Status.RESPONDED)

    def test_get_not_allowed(self):
        self._to_in_treatment()
        self._round()
        _login(self.client, "planner")
        response = self.client.get(reverse("findings:finding_close", args=[self.finding.pk]))
        self.assertEqual(response.status_code, 405)
        self._assert_not_closed()

    def test_closing_note_and_evidence_required(self):
        self._to_in_treatment()
        self._round()
        self._close(data={"closing_note": "", "evidence_reference": "WP-12"})
        self._assert_not_closed()
        self._close(data={"closing_note": "ملاحظة", "evidence_reference": "   "})
        self._assert_not_closed()

    def test_last_round_must_be_completed(self):
        self._to_in_treatment()
        self._round(status=FollowupRoundStatus.PARTIALLY_DONE, user=self.auditor)
        self._close()
        self._assert_not_closed()

    def test_no_round_rejected(self):
        self._to_in_treatment()
        self._close()
        self._assert_not_closed()

    def test_closer_who_recorded_last_round_rejected(self):
        self._to_in_treatment()
        self._round(user=self.supervisor)
        self._close("planner")
        self._assert_not_closed()
        # غيره ذو الصلاحية والنطاق يُغلق.
        self._close("chief")
        self.finding.refresh_from_db()
        self.assertEqual(self.finding.status, Status.CLOSED)

    def test_preparer_cannot_close(self):
        self._to_in_treatment()
        self.finding.prepared_by = self.head
        self.finding.save()
        self._round(user=self.auditor)
        self._close("chief")
        self._assert_not_closed()

    def test_close_rolls_back_when_audit_fails(self):
        self._to_in_treatment()
        self._round()

        def side_effect(event_code, *args, **kwargs):
            if event_code == "finding_closed":
                raise RuntimeError("audit service unavailable")
            return real_record(event_code, *args, **kwargs)

        _login(self.client, "planner")
        with patch("apps.findings.views.record", side_effect=side_effect):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("findings:finding_close", args=[self.finding.pk]), CLOSE_DATA)
        self._assert_not_closed()


class FindingCloseUITests(CloseSetup):
    def test_close_form_shown_to_eligible_closer_only(self):
        self._to_in_treatment()
        self._round()
        url = reverse("findings:finding_detail", args=[self.finding.pk])
        close_url = reverse("findings:finding_close", args=[self.finding.pk])
        _login(self.client, "planner")
        self.assertContains(self.client.get(url), close_url)
        _login(self.client, "auditor1")
        self.assertNotContains(self.client.get(url), close_url)

    def test_close_form_hidden_outside_in_treatment(self):
        url = reverse("findings:finding_detail", args=[self.finding.pk])
        _login(self.client, "planner")
        self.assertNotContains(
            self.client.get(url), reverse("findings:finding_close", args=[self.finding.pk])
        )
