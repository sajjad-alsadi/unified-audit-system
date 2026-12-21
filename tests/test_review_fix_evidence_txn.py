"""ع-07 وع-08: الكتابة في تحليل المعاملات مقصورة على نطاق المهمة، وتحويل استثناء معاملة إلى ملاحظة يخضع لقواعد الكتابة على الملاحظات، ولا ينشئ ملاحظتين بضغط
مزدوج، ولا يخترع خطورة أو احتمالية أو أثراً أو سبباً جذرياً (PRD 9.1، 9.3، B7/D4)."""

from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record as real_record
from apps.engagements.models import Engagement, EngagementMember, EngagementStatus
from apps.findings.models import Finding, RootCauseCategory, Severity
from apps.txn_analysis.models import SuggestedExemption, TxnBatch, TxnRule
from apps.txn_analysis.services import approve_rule, convert_exemption, preview_batch

from tests.test_reports import _login_client
from tests.test_txn_analysis import TxnBaseCase, _row, _txn_csv


def _complete(engagement):
    Engagement.objects.filter(pk=engagement.pk).update(status=EngagementStatus.COMPLETED)


def _soft_delete(engagement):
    Engagement.objects.filter(pk=engagement.pk).update(is_deleted=True)


class TxnScopeTests(TxnBaseCase):
    def _import(self, username):
        _login_client(self.client, username)
        return self.client.post(
            reverse("txn_analysis:import_create"),
            {"engagement": self.engagement.pk, "txn_file": _txn_csv([_row(1, "T-1", "2026-03-08 10:30", "100")])},
        )

    def test_outsider_auditor_cannot_upload_batch(self):
        self.assertEqual(self._import("txn_aud").status_code, 403)
        self.assertFalse(TxnBatch.objects.exists())

    def test_member_cannot_upload_to_completed_engagement(self):
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        _complete(self.engagement)
        self.assertEqual(self._import("txn_aud").status_code, 403)
        self.assertFalse(TxnBatch.objects.exists())

    def test_deleted_engagement_rejected(self):
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        _soft_delete(self.engagement)
        self._import("txn_aud")
        self.assertFalse(TxnBatch.objects.exists())

    def test_import_form_lists_only_writable_engagements(self):
        _login_client(self.client, "txn_aud")
        response = self.client.get(reverse("txn_analysis:import_create"))
        self.assertEqual(list(response.context["engagements"]), [])

    def test_outsider_cannot_commit_or_see_batch(self):
        batch = preview_batch(self.engagement, _txn_csv([_row(1, "T-1", "2026-03-08 10:30", "100")]), self.head)
        _login_client(self.client, "txn_aud")
        self.assertEqual(self.client.post(reverse("txn_analysis:batch_commit", args=[batch.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("txn_analysis:batch_detail", args=[batch.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("txn_analysis:batch_list")), batch.source_filename)
        batch.refresh_from_db()
        self.assertEqual(batch.state, "previewed")

    def test_member_cannot_commit_on_completed_engagement(self):
        EngagementMember.objects.create(engagement=self.engagement, user=self.auditor)
        batch = preview_batch(self.engagement, _txn_csv([_row(1, "T-1", "2026-03-08 10:30", "100")]), self.head)
        _complete(self.engagement)
        _login_client(self.client, "txn_aud")
        self.assertEqual(self.client.post(reverse("txn_analysis:batch_commit", args=[batch.pk])).status_code, 403)
        batch.refresh_from_db()
        self.assertEqual(batch.state, "previewed")


class ExemptionConversionControlTests(TxnBaseCase):
    def setUp(self):
        super().setUp()
        rule = TxnRule.objects.get(code="amount_threshold")
        rule.amount_threshold = Decimal("500")
        rule.save()
        approve_rule(rule, self.supervisor)
        self.batch, _, _ = self._commit([_row(1, "T-1", "2026-03-08 10:30", "900")])
        self.exemption = SuggestedExemption.objects.get(batch=self.batch)
        self.root_cause = RootCauseCategory.objects.get(code="procedures")
        self.url = reverse("txn_analysis:exemption_convert", args=[self.exemption.pk])

    def _classification_post(self, **overrides):
        data = {
            "classify": "1",
            "finding_type": "design_deficiency",
            "likelihood": "confirmed",
            "impact": "severe",
            "risk_category": "fraud_integrity",
            "root_cause_category": str(self.root_cause.pk),
        }
        data.update(overrides)
        return data

    def _member(self, user=None):
        EngagementMember.objects.create(engagement=self.engagement, user=user or self.auditor)

    def test_double_submit_creates_one_finding(self):
        self._member()
        _login_client(self.client, "txn_aud")
        first = self.client.post(self.url, self._classification_post())
        second = self.client.post(self.url, self._classification_post())
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(Finding.objects.filter(engagement=self.engagement).count(), 1)
        self.assertEqual(AuditEvent.objects.filter(event_code="txn_exemption_converted").count(), 1)

    def test_outsider_auditor_rejected(self):
        _login_client(self.client, "txn_aud")
        response = self.client.post(self.url, self._classification_post())
        self.assertIn(response.status_code, (403, 404))
        self.assertFalse(Finding.objects.exists())
        self.exemption.refresh_from_db()
        self.assertIsNone(self.exemption.converted_finding_id)

    def test_outsider_rejected_at_service_level(self):
        with self.assertRaises(PermissionDenied):
            convert_exemption(
                self.exemption,
                self.auditor,
                classification={
                    "finding_type": "design_deficiency",
                    "likelihood": "confirmed",
                    "impact": "severe",
                    "risk_category": "fraud_integrity",
                    "root_cause_category": self.root_cause,
                },
            )
        self.assertFalse(Finding.objects.exists())

    def test_completed_engagement_rejected(self):
        self._member()
        Engagement.objects.filter(pk=self.engagement.pk).update(status=EngagementStatus.COMPLETED)
        _login_client(self.client, "txn_aud")
        self.assertEqual(self.client.post(self.url, self._classification_post()).status_code, 403)
        self.assertFalse(Finding.objects.exists())

    def test_conversion_editor_requires_explicit_classification(self):
        self._member()
        _login_client(self.client, "txn_aud")
        headers = {"HTTP_X_UAS_EDITOR": "1"}
        response = self.client.post(self.url, **headers)
        self.assertContains(response, "data-editor-content")
        self.assertNotContains(response, "<html")
        self.assertFalse(Finding.objects.exists())
        invalid = self.client.post(self.url, self._classification_post(impact=""), **headers)
        self.assertIn("impact", invalid.context["form"].errors)
        self.assertFalse(Finding.objects.exists())
        response = self.client.post(self.url, self._classification_post(), **headers)
        self.assertEqual(response.json()["saved"], reverse("findings:finding_detail", args=[Finding.objects.get().pk]))

    def test_first_press_shows_form_without_creating_finding(self):
        self._member()
        _login_client(self.client, "txn_aud")
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["form"].is_bound)
        self.assertFalse(Finding.objects.exists())
        for name in ("likelihood", "impact", "risk_category", "root_cause_category", "finding_type"):
            self.assertIsNone(response.context["form"][name].value(), name)

    def test_missing_assessment_is_not_defaulted(self):
        self._member()
        _login_client(self.client, "txn_aud")
        response = self.client.post(self.url, self._classification_post(likelihood="", impact=""))
        self.assertEqual(response.status_code, 200)
        self.assertIn("likelihood", response.context["form"].errors)
        self.assertIn("impact", response.context["form"].errors)
        self.assertFalse(Finding.objects.exists())

    def test_service_refuses_missing_classification(self):
        self._member()
        with self.assertRaises(ValidationError):
            convert_exemption(self.exemption, self.auditor, classification={"likelihood": "possible"})
        self.assertFalse(Finding.objects.exists())

    def test_finding_carries_only_user_chosen_assessment(self):
        self._member()
        _login_client(self.client, "txn_aud")
        self.client.post(self.url, self._classification_post())
        finding = Finding.objects.get(engagement=self.engagement)
        self.assertEqual(finding.likelihood, "confirmed")
        self.assertEqual(finding.impact, "severe")
        self.assertEqual(finding.risk_category, "fraud_integrity")
        self.assertEqual(finding.finding_type, "design_deficiency")
        self.assertEqual(finding.root_cause_category, self.root_cause)
        # الخطورة مشتقة من الاختيار (مؤكد × شديد)، لا القيمة الثابتة السابقة «متوسط»
        self.assertEqual(finding.severity, Severity.CRITICAL)
        self.assertEqual(finding.prepared_by, self.auditor)

    def test_conversion_rolls_back_when_audit_fails(self):
        self._member()

        def failing(event_code, *args, **kwargs):
            if event_code == "txn_exemption_converted":
                raise RuntimeError("audit service unavailable")
            return real_record(event_code, *args, **kwargs)

        _login_client(self.client, "txn_aud")
        with patch("apps.txn_analysis.services.record", side_effect=failing):
            with self.assertRaises(RuntimeError):
                self.client.post(self.url, self._classification_post())
        self.assertFalse(Finding.objects.exists())
        self.exemption.refresh_from_db()
        self.assertIsNone(self.exemption.converted_finding_id)
