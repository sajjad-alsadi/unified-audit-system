"""اختبارات إصلاحات جولة الملاحظات المتبقية لمحور الملاحظات (findings)."""

from datetime import timedelta
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.findings.models import (
    FollowupRound,
    FollowupRoundStatus,
    Finding,
    Impact,
    Likelihood,
    Recommendation,
    Severity,
    Status,
)

from tests.base import BaseUserTestCase
from tests.test_findings_views import FindingFixtureMixin
from tests.test_findings_views import _login
from tests.test_followup import FollowupSetup


class MaterialityOnSeverityDropTests(FindingFixtureMixin, BaseUserTestCase):
    """م-12: خفض الخطورة من «عالي» يمسح الجوهرية التلقائية بدل خطأ 500."""

    def test_edit_lowering_severity_clears_automatic_materiality(self):
        finding = self._create_finding()
        self.assertEqual(finding.severity, Severity.HIGH)
        self.assertTrue(finding.is_material)
        data = self._create_data(likelihood=Likelihood.UNLIKELY, impact=Impact.MINOR)
        response = self.client.post(reverse("findings:finding_edit", args=[finding.pk]), data)
        self.assertEqual(response.status_code, 302)
        finding.refresh_from_db()
        self.assertEqual(finding.severity, Severity.LOW)
        self.assertFalse(finding.is_material)

    def test_manual_materiality_survives_severity_change(self):
        finding = self._create_finding(likelihood=Likelihood.RARE, impact=Impact.MINOR)
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"is_material": "on", "materiality_override_reason": "أثر تراكمي مع ملاحظات سابقة."},
        )
        _login(self.client, "auditor1")
        data = self._create_data(likelihood=Likelihood.RARE, impact=Impact.NEGLIGIBLE)
        self.client.post(reverse("findings:finding_edit", args=[finding.pk]), data)
        finding.refresh_from_db()
        self.assertEqual(finding.severity, Severity.VERY_LOW)
        self.assertTrue(finding.is_material)


class FollowupRoundNumberTests(FollowupSetup):
    """م-13: رقم الجولة بعد إلغاء جولة وسطى لا يصطدم بجولة نشطة."""

    def test_cancelling_earlier_round_does_not_block_new_round(self):
        self._to_in_treatment()
        first = self._make_round()
        second = self._make_round()
        self.assertEqual((first.round_number, second.round_number), (1, 2))
        first.cancel(self.head)
        third = self._make_round()
        self.assertEqual(third.round_number, 3)
        self.assertEqual(
            FollowupRound.objects.filter(recommendation=self.recommendation, is_deleted=False).count(),
            2,
        )


class SendAndDeadlineTests(FindingFixtureMixin, BaseUserTestCase):
    """م-15: التمديد لا يقصّر المهلة ولا ينزل دون 3 أيام عمل؛ ن-19: لا إرسال دون عميل تدقيق نشط."""

    def _send(self, finding):
        _login(self.client, "planner")
        return self.client.post(reverse("findings:finding_send_to_auditee", args=[finding.pk]), {"deadline_days": 3})

    def _sent_finding(self):
        self.auditee.entity = self.entity
        self.auditee.save(update_fields=["entity"])
        finding = self._approved_finding()
        self._send(finding)
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.SENT_TO_AUDITEE)
        return finding

    def test_send_rejected_without_active_auditee_account(self):
        finding = self._approved_finding()
        self._send(finding)
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.APPROVED)
        self.assertIsNone(finding.response_deadline)
        self.assertFalse(AuditEvent.objects.filter(event_code="finding_sent_to_auditee").exists())

    def test_send_succeeds_with_active_auditee_account(self):
        self._sent_finding()
        self.assertInAuditLog("finding_sent_to_auditee", username="planner")

    def test_extension_cannot_shorten_current_deadline(self):
        finding = self._sent_finding()
        far = timezone.now() + timedelta(days=40)
        Finding.objects.filter(pk=finding.pk).update(response_deadline=far)
        _login(self.client, "planner")
        self.client.post(
            reverse("findings:finding_extend_deadline", args=[finding.pk]),
            {"deadline_days": 4, "reason": "طلب الجهة وقتاً إضافياً."},
        )
        finding.refresh_from_db()
        self.assertEqual(finding.response_deadline, far)
        self.assertFalse(AuditEvent.objects.filter(event_code="response_deadline_extended").exists())

    def test_extension_below_minimum_rejected(self):
        finding = self._sent_finding()
        before = finding.response_deadline
        _login(self.client, "planner")
        self.client.post(
            reverse("findings:finding_extend_deadline", args=[finding.pk]),
            {"deadline_days": 1, "reason": "طلب الجهة."},
        )
        finding.refresh_from_db()
        self.assertEqual(finding.response_deadline, before)

    def test_extension_beyond_current_deadline_accepted(self):
        finding = self._sent_finding()
        before = finding.response_deadline
        _login(self.client, "planner")
        self.client.post(
            reverse("findings:finding_extend_deadline", args=[finding.pk]),
            {"deadline_days": 10, "reason": "طلب الجهة وقتاً إضافياً."},
        )
        finding.refresh_from_db()
        self.assertGreater(finding.response_deadline, before)
        self.assertInAuditLog("response_deadline_extended", username="planner")


class HeadDecisionStateTests(FindingFixtureMixin, BaseUserTestCase):
    """م-16، ن-24: قرارات الجوهرية والتحمّل قبل الإرسال فقط مع إعادة الاعتماد، وسبب إلزامي لرفع الحجز."""

    def _low_finding(self, username="auditor1"):
        return self._create_finding(username, likelihood=Likelihood.RARE, impact=Impact.MINOR)

    def test_materiality_rejected_after_sending(self):
        finding = self._low_finding()
        Finding.objects.filter(pk=finding.pk).update(status=Status.SENT_TO_AUDITEE)
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"is_material": "on", "materiality_override_reason": "أثر تراكمي."},
        )
        finding.refresh_from_db()
        self.assertFalse(finding.is_material)

    def test_tolerance_rejected_after_closure(self):
        finding = self._create_finding()
        Finding.objects.filter(pk=finding.pk).update(status=Status.CLOSED)
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_tolerance", args=[finding.pk]),
            {"tolerance_breach": "on", "reason": "تجاوز الحد المعتمد."},
        )
        finding.refresh_from_db()
        self.assertFalse(finding.tolerance_breach)

    def test_decision_on_approved_finding_requires_reapproval(self):
        finding = self._approved_finding()
        self.assertEqual(finding.status, Status.APPROVED)
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_tolerance", args=[finding.pk]),
            {"tolerance_breach": "on", "reason": "تجاوز الحد المعتمد."},
        )
        finding.refresh_from_db()
        self.assertTrue(finding.tolerance_breach)
        self.assertEqual(finding.status, Status.DRAFT)
        self.assertIsNone(finding.submitted_at)
        self.assertTrue(finding.return_reason)

    def test_head_cannot_decide_materiality_of_own_finding(self):
        finding = self._low_finding(username="chief")
        self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"is_material": "on", "materiality_override_reason": "أثر تراكمي."},
        )
        finding.refresh_from_db()
        self.assertFalse(finding.is_material)

    def test_unmark_reason_recorded_in_event(self):
        finding = self._low_finding()
        _login(self.client, "chief")
        self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"is_material": "on", "materiality_override_reason": "أثر تراكمي."},
        )
        self.client.post(
            reverse("findings:finding_materiality", args=[finding.pk]),
            {"materiality_override_reason": "زال الأثر بعد التحقق."},
        )
        reasons = [
            event.detail.get("reason")
            for event in AuditEvent.objects.filter(event_code="finding_materiality_overridden")
        ]
        self.assertIn("زال الأثر بعد التحقق.", reasons)

    def test_hold_lift_requires_reason(self):
        finding = self._create_finding(source="regulatory_report")
        self.assertTrue(finding.regulatory_hold)
        _login(self.client, "chief")
        self.client.post(reverse("findings:finding_hold_lift", args=[finding.pk]), {"reason": ""})
        finding.refresh_from_db()
        self.assertTrue(finding.regulatory_hold)
        self.client.post(reverse("findings:finding_hold_lift", args=[finding.pk]), {"reason": "انتهت المتطلبات الرقابية."})
        finding.refresh_from_db()
        self.assertFalse(finding.regulatory_hold)
        event = self.assertInAuditLog("finding_regulatory_hold_lifted", username="chief")
        self.assertEqual(event.detail.get("reason"), "انتهت المتطلبات الرقابية.")


PAN = "4111 1111 1111 1111"


class PanInFreeTextTests(FindingFixtureMixin, BaseUserTestCase):
    """م-17: الحقول النصية الحرة ترفض رقم البطاقة الكامل كما ترفضه الأدلة."""

    def test_finding_create_rejects_pan_in_statement(self):
        _login(self.client, "auditor1")
        data = self._create_data(statement=f"العملية على البطاقة {PAN} لم تُراجع.")
        response = self.client.post(reverse("findings:finding_create", args=[self.engagement.pk]), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Finding.objects.exists())

    def test_masked_number_accepted(self):
        finding = self._create_finding(statement="العملية على البطاقة 411111******1111 لم تُراجع.")
        self.assertIn("******", finding.statement)

    def test_recommendation_and_closure_forms_reject_pan(self):
        from apps.findings.forms import FindingCloseForm, FollowupRoundForm, RecommendationForm

        recommendation = RecommendationForm({"title_ar": "عنوان", "text_ar": f"راجِع البطاقة {PAN}"})
        self.assertFalse(recommendation.is_valid())
        self.assertIn("text_ar", recommendation.errors)
        followup = FollowupRoundForm({"status": FollowupRoundStatus.IN_PROGRESS, "progress_notes": PAN})
        self.assertFalse(followup.is_valid())
        self.assertIn("progress_notes", followup.errors)
        close = FindingCloseForm({"closing_note": "تمت المعالجة.", "evidence_reference": PAN})
        self.assertFalse(close.is_valid())
        self.assertIn("evidence_reference", close.errors)


class EditAfterSubmissionTests(FindingFixtureMixin, BaseUserTestCase):
    """ن-22: تعديل الملاحظة أو توصياتها بعد التقديم يسحب التقديم فيلزم تقديم جديد قبل الاعتماد."""

    def _submitted(self):
        finding = self._create_finding()
        Recommendation.objects.create(finding=finding, title_ar="توصية", text_ar="نص التوصية.")
        self.client.post(reverse("findings:finding_submit", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertIsNotNone(finding.submitted_at)
        return finding

    def test_edit_withdraws_submission_and_blocks_approval(self):
        finding = self._submitted()
        data = self._create_data(statement="نص معدَّل بعد التقديم.")
        self.client.post(reverse("findings:finding_edit", args=[finding.pk]), data)
        finding.refresh_from_db()
        self.assertIsNone(finding.submitted_at)
        _login(self.client, "planner")
        self.client.post(reverse("findings:finding_approve", args=[finding.pk]))
        finding.refresh_from_db()
        self.assertEqual(finding.status, Status.DRAFT)

    def test_recommendation_change_withdraws_submission(self):
        finding = self._submitted()
        self.client.post(
            reverse("findings:recommendation_create", args=[finding.pk]),
            {"title_ar": "توصية ثانية", "text_ar": "نص التوصية الثانية."},
        )
        finding.refresh_from_db()
        self.assertIsNone(finding.submitted_at)


class FollowupExportInjectionTests(FollowupSetup):
    """ن-25: تصدير المتابعة يعطّل الصيغ في الخلايا النصية."""

    def test_formula_in_entity_label_exported_as_text(self):
        import io

        import openpyxl

        from apps.universe.models import AuditableEntity

        self._to_in_treatment()
        # اسم الجهة المعروض يبدأ برمزها، فرمز يبدأ بـ«=» يصير صيغة في Excel قبل الإصلاح.
        AuditableEntity.objects.filter(pk=self.finding.engagement.linked_entity_id).update(code="=1+1")
        _login(self.client, "chief")
        response = self.client.get(reverse("findings:followup_export"), {"tab": "under_followup"})
        workbook = openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content)))
        cells = [cell for row in workbook.active.iter_rows(min_row=2) for cell in row]
        self.assertTrue(cells)
        self.assertFalse([cell for cell in cells if cell.data_type == "f"])


class RepeatCandidatesScopeTests(FindingFixtureMixin, BaseUserTestCase):
    """ن-23: مرشحو «الملاحظة السابقة» ضمن ما يراه المستخدم فقط."""

    def test_candidates_limited_to_visible_findings(self):
        from django.test import RequestFactory

        from apps.findings.views import _repeat_candidates, visible_findings

        previous = self._create_finding()
        Finding.objects.filter(pk=previous.pk).update(status=Status.CLOSED)
        current = self._create_finding(username="auditor2", title_ar="ملاحظة حالية")
        request = RequestFactory().get("/")
        request.user = self.other_supervisor
        self.assertFalse(visible_findings(self.other_supervisor).filter(pk=previous.pk).exists())
        self.assertFalse(_repeat_candidates(request, current).filter(pk=previous.pk).exists())
        request.user = self.head
        self.assertTrue(_repeat_candidates(request, current).filter(pk=previous.pk).exists())
