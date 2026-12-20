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

