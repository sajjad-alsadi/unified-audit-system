"""ن-11: المُعِدّ يقدّم التقرير للمراجعة، والمراجعة خطوة صريحة لحامل report.review، والاعتماد بعدها."""
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.reports.models import PeriodicReport, ReportState
from tests.test_review_fix_reports import AUDIT_DOWN, ReportFixBase, _login_client


class ReportReviewStepTests(ReportFixBase):
    def test_preparer_submits_without_becoming_reviewer(self):
        report = self._report(created_by=self.auditor)
        _login_client(self.client, "rep_aud")
        self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        self.assertIsNone(report.reviewed_by)
        self.assertTrue(AuditEvent.objects.filter(event_code="report_submitted_review", object_id=str(report.pk)).exists())

    def test_reviewer_without_create_permission_cannot_submit(self):
        report = self._report(created_by=self.auditor)
        _login_client(self.client, "rep_sup")
        response = self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
        self.assertEqual(response.status_code, 403)
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.DRAFT)

    def test_explicit_review_records_reviewer(self):
        report = self._report(created_by=self.auditor, state=ReportState.UNDER_REVIEW)
        _login_client(self.client, "rep_sup")
        self.client.post(reverse("reports:report_review", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.reviewed_by, self.supervisor)
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        self.assertTrue(AuditEvent.objects.filter(event_code="report_reviewed", object_id=str(report.pk)).exists())

    def test_preparer_cannot_review_own_report(self):
        report = self._report(created_by=self.head, state=ReportState.UNDER_REVIEW)
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_review", args=[report.pk]))
        report.refresh_from_db()
        self.assertIsNone(report.reviewed_by)
        self.assertFalse(AuditEvent.objects.filter(event_code="report_reviewed").exists())

    def test_model_rejects_preparer_as_reviewer_without_state_change(self):
        report = self._report(created_by=self.head, state=ReportState.UNDER_REVIEW)
        report.reviewed_by = self.head
        with self.assertRaises(ValidationError):
            report.save()

    def test_approval_requires_completed_review(self):
        report = self._report(created_by=self.auditor, state=ReportState.UNDER_REVIEW)
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_approve", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.UNDER_REVIEW)
        self.assertIsNone(report.approved_by)
        self.assertFalse(AuditEvent.objects.filter(event_code="report_approved").exists())

    def test_full_cycle_preparer_reviewer_approver(self):
        report = self._report(created_by=self.auditor)
        _login_client(self.client, "rep_aud")
        self.client.post(reverse("reports:report_submit_review", args=[report.pk]))
        _login_client(self.client, "rep_sup")
        self.client.post(reverse("reports:report_review", args=[report.pk]))
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_approve", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.APPROVED)
        self.assertEqual(
            (report.created_by, report.reviewed_by, report.approved_by),
            (self.auditor, self.supervisor, self.head),
        )

    def test_return_to_draft_clears_review_so_resubmission_needs_new_review(self):
        report = self._report(created_by=self.auditor, state=ReportState.UNDER_REVIEW)
        PeriodicReport.objects.filter(pk=report.pk).update(reviewed_by=self.supervisor)
        _login_client(self.client, "rep_sup")
        self.client.post(reverse("reports:report_return_draft", args=[report.pk]))
        report.refresh_from_db()
        self.assertEqual(report.state, ReportState.DRAFT)
        self.assertIsNone(report.reviewed_by)

    def test_review_rolls_back_when_audit_fails(self):
        report = self._report(created_by=self.auditor, state=ReportState.UNDER_REVIEW)
        _login_client(self.client, "rep_sup")
        with patch("apps.reports.views.record", side_effect=AUDIT_DOWN):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("reports:report_review", args=[report.pk]))
        report.refresh_from_db()
        self.assertIsNone(report.reviewed_by)
