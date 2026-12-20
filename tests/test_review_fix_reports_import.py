"""إصلاحات المراجعة في مستورِد Excel: كل صف عبر تحقق نموذج الملاحظة (ع-11) وحدث السجل داخل المعاملة (ع-01)."""
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement
from apps.findings.models import Finding, Recommendation, RootCauseCategory
from apps.reports import importer
from apps.reports.models import ImportState, ReportImportBatch
from tests import test_reports_import as import_tests

AUDIT_DOWN = RuntimeError("audit service unavailable")


_csv_path = import_tests._csv_path


class ImportFixBase(TestCase):
    # إعداد ReportImportBase ومساعداته دون وراثة اختباراته (لا تُعاد في هذا الملف).
    setUp = import_tests.ReportImportBase.setUp
    _row_by_dict = import_tests.ReportImportBase._row_by_dict
    _valid_row = import_tests.ReportImportBase._valid_row

    def _preview(self, rows):
        path = _csv_path(rows)
        try:
            with path.open("rb") as handle:
                batch, _parsed = importer.preview_batch(handle, self.head)
        finally:
            path.unlink()
        self.assertEqual(batch.rows_failed, 0)
        return batch

    def _live_finding(self, approved=False):
        finding = Finding.objects.create(
            engagement=self.engagement,
            title_ar="ملاحظة نظامية",
            statement="الواقع",
            cause="السبب",
            effect="الأثر",
            recommendation_summary="التوصية",
            finding_type="operating_deficiency",
            likelihood="likely",
            impact="high",
            source="internal_audit",
            risk_category="infosec",
            root_cause_category=RootCauseCategory.objects.get(code="procedures"),
            prepared_by=self.head,
        )
        if approved:
            Recommendation.objects.create(finding=finding, title_ar="توصية", text_ar="نص التوصية.")
            finding.submitted_at = timezone.now()
            finding.submitted_by = self.head
            finding.status = "approved"
            finding.approved_by = self.supervisor
            finding.approved_at = timezone.now()
            finding.save()
        return finding


class ImporterFindingInvariantTests(ImportFixBase):
    def test_row_violating_finding_invariant_rejects_whole_batch(self):
        # علامة التكرار بلا مرجع ملاحظة سابقة تخالف Finding.clean() — كان bulk_create يتجاوزها.
        batch = self._preview(
            [
                self._valid_row(),
                self._row_by_dict(self._valid_row(), finding_number="2", is_repeat="yes"),
            ]
        )
        with self.assertRaises(ValidationError) as ctx:
            importer.commit_batch(batch, self.head)
        self.assertIn("2", " ".join(ctx.exception.messages))
        self.assertEqual(Finding.objects.count(), 0)
        batch.refresh_from_db()
        self.assertEqual(batch.state, ImportState.PREVIEWED)
        self.assertFalse(AuditEvent.objects.filter(event_code="report_import_finding_created").exists())
        self.assertFalse(AuditEvent.objects.filter(event_code="report_import_committed").exists())

    def test_import_cannot_close_live_approved_finding(self):
        finding = self._live_finding(approved=True)
        batch = self._preview([self._row_by_dict(self._valid_row(), finding_number=finding.finding_number)])
        with self.assertRaises(ValidationError):
            importer.commit_batch(batch, self.head)
        finding.refresh_from_db()
        self.assertEqual(finding.status, "approved")
        self.assertIsNone(finding.closed_at)
        self.assertFalse(AuditEvent.objects.filter(event_code="report_import_finding_updated").exists())

    def test_import_does_not_update_soft_deleted_finding(self):
        finding = self._live_finding()
        finding.archive(self.head)
        batch = self._preview(
            [self._row_by_dict(self._valid_row(), finding_number=finding.finding_number, status="draft", closed_at="")]
        )
        with self.assertRaises(ValidationError):
            importer.commit_batch(batch, self.head)
        finding.refresh_from_db()
        self.assertTrue(finding.is_deleted)
        self.assertEqual(finding.title_ar, "ملاحظة نظامية")

    def test_imported_regulatory_finding_gets_regulatory_hold(self):
        batch = self._preview([self._row_by_dict(self._valid_row(), source="regulatory_report")])
        importer.commit_batch(batch, self.head)
        finding = Finding.objects.get(engagement=self.engagement, finding_number="1")
        self.assertTrue(finding.regulatory_hold)
        self.assertEqual(finding.status, "closed")
        finding.full_clean()

    def test_import_into_completed_engagement_rejected(self):
        Engagement.objects.filter(pk=self.engagement.pk).update(status="completed")
        batch = self._preview([self._valid_row()])
        with self.assertRaises(ValidationError):
            importer.commit_batch(batch, self.head)
        self.assertEqual(Finding.objects.count(), 0)


class ImporterAtomicityTests(ImportFixBase):
    def test_commit_rolls_back_when_audit_fails(self):
        batch = self._preview([self._valid_row()])
        with patch("apps.reports.importer.record", side_effect=AUDIT_DOWN):
            with self.assertRaises(RuntimeError):
                importer.commit_batch(batch, self.head)
        self.assertEqual(Finding.objects.count(), 0)
        batch.refresh_from_db()
        self.assertEqual(batch.state, ImportState.PREVIEWED)
        self.assertIsNone(batch.committed_by)

    def test_preview_rolls_back_and_removes_file_when_audit_fails(self):
        path = _csv_path([self._valid_row()])
        saved = []
        real_save = ReportImportBatch.save

        def tracking_save(instance, *args, **kwargs):
            real_save(instance, *args, **kwargs)
            if instance.source_file:
                saved.append((instance.source_file.storage, instance.source_file.name))

        try:
            with patch.object(ReportImportBatch, "save", tracking_save):
                with patch("apps.reports.importer.record", side_effect=AUDIT_DOWN):
                    with self.assertRaises(RuntimeError):
                        with path.open("rb") as handle:
                            importer.preview_batch(handle, self.head)
        finally:
            path.unlink()
        self.assertFalse(ReportImportBatch.objects.exists())
        self.assertEqual(len(saved), 1)
        storage, name = saved[0]
        self.assertFalse(storage.exists(name))

    def test_reject_rolls_back_when_audit_fails(self):
        batch = self._preview([self._valid_row()])
        with patch("apps.reports.importer.record", side_effect=AUDIT_DOWN):
            with self.assertRaises(RuntimeError):
                importer.reject_batch(batch, self.head)
        batch.refresh_from_db()
        self.assertEqual(batch.state, ImportState.PREVIEWED)
