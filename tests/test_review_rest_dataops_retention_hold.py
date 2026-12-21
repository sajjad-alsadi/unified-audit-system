"""إصلاحات المراجعة (الجولة الباقية) — محور dataops.

م-30 (جانب الاحتفاظ): فصل رافع الحجز الرقابي عن معتمد الإتلاف، وحجز فئة الامتثال الرقابي تلقائياً (PRD س8.1/س8.2).
"""

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.findings.models import Finding, RiskCategory
from apps.retention import destruction
from apps.retention.models import DestructionRequest
from apps.retention.service import build_candidates

from tests.test_retention_destruction import DestructionSetup


class RegulatoryHoldSeparationTests(DestructionSetup):
    """م-30 (جانب الاحتفاظ): رافع الحجز لا يعتمد الإتلاف، وفئة الامتثال الرقابي محجوزة تلقائياً."""

    def test_hold_lifter_cannot_approve_destruction(self):
        engagement = self.make_old_completed_engagement()
        Finding.objects.filter(engagement=engagement).update(
            regulatory_hold=False,
            regulatory_hold_lifted_by=self.head,
            regulatory_hold_lifted_at=timezone.now(),
        )
        request = destruction.create_batch_request(engagement, self.auditor)
        with self.assertRaises(ValidationError):
            destruction.approve_request(request, self.head)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.REQUESTED)

    def test_another_head_can_approve_after_lift(self):
        from tests.base import make_user

        deputy = make_user("deputy_head", "head")
        engagement = self.make_old_completed_engagement()
        Finding.objects.filter(engagement=engagement).update(
            regulatory_hold=False,
            regulatory_hold_lifted_by=self.head,
            regulatory_hold_lifted_at=timezone.now(),
        )
        request = destruction.create_batch_request(engagement, self.auditor)
        destruction.approve_request(request, deputy)
        request.refresh_from_db()
        self.assertEqual(request.status, DestructionRequest.Status.APPROVED)

    def test_regulatory_compliance_finding_blocks_destruction(self):
        engagement = self.make_old_completed_engagement()
        Finding.objects.filter(engagement=engagement).update(risk_category=RiskCategory.REGULATORY_COMPLIANCE)
        with self.assertRaises(ValidationError):
            destruction.create_batch_request(engagement, self.auditor)
        data = build_candidates()
        self.assertNotIn(engagement.engagement_number, {row["engagement_number"] for row in data["candidates"]})
        self.assertIn(engagement.engagement_number, {row["engagement_number"] for row in data["holds"]})

    def test_regulatory_compliance_finding_added_after_request_blocks_approval(self):
        engagement = self.make_old_completed_engagement()
        request = destruction.create_batch_request(engagement, self.auditor)
        Finding.objects.filter(engagement=engagement).update(risk_category=RiskCategory.REGULATORY_COMPLIANCE)
        with self.assertRaises(ValidationError):
            destruction.approve_request(request, self.head)
