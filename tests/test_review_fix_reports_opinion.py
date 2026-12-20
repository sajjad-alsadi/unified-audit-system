"""إصلاحات المراجعة في الرأي المهني السنوي: من حرّر النص لا يعتمده (ع-03)، والحدث داخل المعاملة (ع-01)."""
import hashlib
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.reports.models import AnnualAuditOpinion, ReportType
from tests import test_review_fix_reports as cycle_tests
from tests.base import make_user

AUDIT_DOWN = cycle_tests.AUDIT_DOWN
_login_client = cycle_tests._login_client


class AnnualOpinionEditApprovalTests(cycle_tests.ReportFixBase):
    """ع-03: من حرّر نص الرأي لا يعتمده، وبصمة النص القديم والجديد في الحدث."""

    def setUp(self):
        super().setUp()
        self.head2 = make_user("rep_head2", role_code="head")
        self.report = self._report(created_by=self.auditor, report_type=ReportType.ANNUAL_INTERNAL_AUDIT)

    def _write(self, username, body):
        _login_client(self.client, username)
        return self.client.post(reverse("reports:annual_opinion_write", args=[self.report.pk]), {"body": body})

    def _approve(self, username):
        _login_client(self.client, username)
        return self.client.post(reverse("reports:annual_opinion_approve", args=[self.report.pk]))

    def test_head_rewrites_auditor_opinion_then_cannot_approve_it(self):
        self._write("rep_aud", "مسودة المدقق للرأي المهني.")
        self._write("rep_head", "نص أعاد مدير القسم كتابته.")
        opinion = AnnualAuditOpinion.objects.get(report=self.report)
        self.assertEqual(opinion.prepared_by, self.auditor)
        self.assertEqual(opinion.last_edited_by, self.head)
        response = self._approve("rep_head")
        self.assertEqual(response.status_code, 403)
        opinion.refresh_from_db()
        self.assertIsNone(opinion.approved_at)
        self.assertFalse(AuditEvent.objects.filter(event_code="annual_opinion_approved").exists())
        response = self._approve("rep_head2")
        self.assertEqual(response.status_code, 302)
        opinion.refresh_from_db()
        self.assertEqual(opinion.approved_by, self.head2)

    def test_earlier_editor_cannot_approve_after_someone_else_edits_again(self):
        self._write("rep_aud", "مسودة أولى.")
        self._write("rep_head", "تعديل مدير القسم.")
        self._write("rep_aud", "تعديل المدقق الأخير.")
        opinion = AnnualAuditOpinion.objects.get(report=self.report)
        self.assertEqual(opinion.last_edited_by, self.auditor)
        self.assertEqual(self._approve("rep_head").status_code, 403)
        opinion.refresh_from_db()
        self.assertIsNone(opinion.approved_at)

    def test_save_event_records_old_and_new_body_fingerprints(self):
        first, second = "مسودة أولى.", "نص معدّل أطول من السابق."
        self._write("rep_aud", first)
        self._write("rep_head", second)
        events = AuditEvent.objects.filter(event_code="annual_opinion_saved").order_by("created_at")
        self.assertEqual(events.count(), 2)
        created, edited = events
        self.assertIsNone(created.detail["previous_sha256"])
        self.assertEqual(created.detail["sha256"], hashlib.sha256(first.encode()).hexdigest())
        self.assertEqual(edited.detail["previous_sha256"], hashlib.sha256(first.encode()).hexdigest())
        self.assertEqual(edited.detail["sha256"], hashlib.sha256(second.encode()).hexdigest())
        self.assertEqual((edited.detail["previous_length"], edited.detail["length"]), (len(first), len(second)))
        self.assertTrue(edited.detail["body_changed"])

    def test_model_rejects_last_editor_as_approver(self):
        opinion = AnnualAuditOpinion.objects.create(
            report=self.report, body="نص", prepared_by=self.auditor, last_edited_by=self.head
        )
        opinion.approved_by = self.head
        opinion.approved_at = timezone.now()
        with self.assertRaises(ValidationError):
            opinion.save()

    def test_opinion_save_rolls_back_when_audit_fails(self):
        self._write("rep_aud", "مسودة أولى.")
        _login_client(self.client, "rep_head")
        with patch("apps.reports.services.record", side_effect=AUDIT_DOWN):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("reports:annual_opinion_write", args=[self.report.pk]), {"body": "تعديل لا يُحفظ."}
                )
        opinion = AnnualAuditOpinion.objects.get(report=self.report)
        self.assertEqual(opinion.body, "مسودة أولى.")
        self.assertEqual(opinion.last_edited_by, self.auditor)

    def test_opinion_approve_rolls_back_when_audit_fails(self):
        self._write("rep_aud", "مسودة المدقق.")
        _login_client(self.client, "rep_head")
        with patch("apps.reports.services.record", side_effect=AUDIT_DOWN):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("reports:annual_opinion_approve", args=[self.report.pk]))
        opinion = AnnualAuditOpinion.objects.get(report=self.report)
        self.assertIsNone(opinion.approved_at)
        self.assertIsNone(opinion.approved_by)
