"""م-37: معاينة التقرير الصادر تقدّم النسخة المخزّنة، ومعاينة غيره بعلامة مائية دائماً، والعرض مسجَّل.
م-38: الملف الموزَّع يُتحقق من بصمته قبل التوزيع، والتنزيل وعرض كلمة المرور مسجَّلان.
"""
import shutil
import tempfile
from io import BytesIO
from unittest.mock import patch

import pikepdf
from django.test import override_settings
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.findings.models import Status
from apps.reports import distribution as distribution_service
from apps.reports.models import PeriodicReport, RecipientEntity, ReportState, ReportType, ReportVersion
from tests.base import REPORT_DETAILS
from tests.test_review_fix_reports import AUDIT_DOWN, ReportFixBase, _login_client


def _pdf_bytes(pages=1):
    pdf = pikepdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(72, 72))
    buffer = BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()


class MediaMixin:
    def setUp(self):
        super().setUp()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.rendered = []

        def fake_html_to_pdf(html):
            self.rendered.append(html)
            return _pdf_bytes()

        patcher = patch("apps.reports.pdf.html_to_pdf", side_effect=fake_html_to_pdf)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _tamper_file(self, version):
        # تعديل الملف المخزَّن على القرص بعد إصداره (لا يمكن تعديل البصمة نفسها: ORM ومشغّل PostgreSQL يمنعانه).
        with open(version.file.path, "wb") as handle:
            handle.write(_pdf_bytes(pages=2))

    def _report_with_version(self, state=ReportState.ISSUED, content=None):
        report = PeriodicReport.objects.create(
            report_type=ReportType.ENGAGEMENT_RESULTS,
            engagement=self.engagement,
            period_year=2026,
            report_number=1,
            created_by=self.auditor,
            **REPORT_DETAILS,
        )
        PeriodicReport.objects.filter(pk=report.pk).update(state=state, reviewed_by=self.supervisor, approved_by=self.head)
        report.refresh_from_db()
        version = ReportVersion(report=report, version_no=1, created_by=self.head, is_watermarked=False)
        version.file.save("v1.pdf", BytesIO(content or _pdf_bytes()), save=True)
        return report, version


class IssuedPreviewTests(MediaMixin, ReportFixBase):
    def test_issued_report_preview_serves_stored_version_not_regenerated(self):
        report, version = self._report_with_version()
        version.file.open("rb")
        stored = version.file.read()
        version.file.close()
        _login_client(self.client, "rep_view")
        response = self.client.get(reverse("reports:report_pdf", args=[report.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, stored)
        self.assertEqual(self.rendered, [])
        event = AuditEvent.objects.get(event_code="report_pdf_viewed", object_id=str(report.pk))
        self.assertEqual(event.detail["source"], "stored_version")
        self.assertEqual(event.detail["version_no"], 1)

    def test_issued_preview_refuses_tampered_stored_file(self):
        report, version = self._report_with_version()
        self._tamper_file(version)
        _login_client(self.client, "rep_view")
        response = self.client.get(reverse("reports:report_pdf", args=[report.pk]))
        self.assertEqual(response.status_code, 302)
        event = AuditEvent.objects.get(event_code="report_version_integrity_failed", object_id=str(report.pk))
        self.assertEqual(event.detail["reason"], "sha256_mismatch")

    def test_non_issued_preview_is_always_watermarked_and_logged(self):
        self._make_finding(finding_number=1, status=Status.APPROVED, title_ar="عنوان حي")
        report = PeriodicReport.objects.create(
            report_type=ReportType.ENGAGEMENT_RESULTS,
            engagement=self.engagement,
            period_year=2026,
            report_number=2,
            created_by=self.auditor,
            **REPORT_DETAILS,
        )
        _login_client(self.client, "rep_view")
        response = self.client.get(reverse("reports:report_pdf", args=[report.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('class="watermark"', self.rendered[-1])
        event = AuditEvent.objects.get(event_code="report_pdf_viewed", object_id=str(report.pk))
        self.assertEqual(event.detail["source"], "preview")

    def test_approved_preview_shows_frozen_snapshot_watermarked(self):
        finding = self._make_finding(finding_number=1, status=Status.APPROVED, title_ar="عنوان وقت الاعتماد")
        report = PeriodicReport.objects.create(
            report_type=ReportType.ENGAGEMENT_RESULTS,
            engagement=self.engagement,
            period_year=2026,
            report_number=3,
            created_by=self.auditor,
            **REPORT_DETAILS,
        )
        PeriodicReport.objects.filter(pk=report.pk).update(state=ReportState.UNDER_REVIEW, reviewed_by=self.supervisor)
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_approve", args=[report.pk]))
        type(finding).objects.filter(pk=finding.pk).update(title_ar="عنوان بعد الاعتماد")
        self.client.get(reverse("reports:report_pdf", args=[report.pk]))
        self.assertIn("عنوان وقت الاعتماد", self.rendered[-1])
        self.assertIn('class="watermark"', self.rendered[-1])

    def test_preview_fails_closed_when_audit_fails(self):
        report, _version = self._report_with_version()
        _login_client(self.client, "rep_view")
        with patch("apps.reports.views.record", side_effect=AUDIT_DOWN):
            with self.assertRaises(RuntimeError):
                self.client.get(reverse("reports:report_pdf", args=[report.pk]))


class DistributionIntegrityTests(MediaMixin, ReportFixBase):
    def _distribute(self, version):
        distribution, password = distribution_service.create_distribution(
            version=version,
            recipient_entity=RecipientEntity.COMPLIANCE,
            distributed_on="2026-01-01",
            channel="تسليم مباشر",
            created_by=self.head,
        )
        return distribution, password

    def test_distribute_refuses_version_whose_file_no_longer_matches_fingerprint(self):
        report, version = self._report_with_version()
        self._tamper_file(version)
        _login_client(self.client, "rep_head")
        self.client.post(
            reverse("reports:report_distribute", args=[report.pk]),
            {"recipient_entity": RecipientEntity.COMPLIANCE, "channel": "تسليم مباشر", "distributed_on": "2026/01/02"},
        )
        self.assertFalse(AuditEvent.objects.filter(event_code="report_distributed").exists())
        self.assertEqual(version.distributions.count(), 0)
        self.assertTrue(AuditEvent.objects.filter(event_code="report_version_integrity_failed").exists())

    def test_download_refuses_file_that_does_not_match_fingerprint(self):
        _report, version = self._report_with_version()
        distribution, _password = self._distribute(version)
        self._tamper_file(version)
        _login_client(self.client, "rep_head")
        response = self.client.get(reverse("reports:distribution_download", args=[distribution.pk]))
        self.assertEqual(response.status_code, 302)
        event = AuditEvent.objects.get(event_code="distribution_download_failed")
        self.assertEqual(event.detail["reason"], "sha256_mismatch")
        self.assertFalse(AuditEvent.objects.filter(event_code="distribution_downloaded").exists())

    def test_successful_download_is_logged_without_password(self):
        _report, version = self._report_with_version()
        distribution, password = self._distribute(version)
        _login_client(self.client, "rep_head")
        response = self.client.get(reverse("reports:distribution_download", args=[distribution.pk]))
        self.assertEqual(response.status_code, 200)
        event = AuditEvent.objects.get(event_code="distribution_downloaded", object_id=str(distribution.pk))
        self.assertEqual(event.detail["version_no"], 1)
        self.assertNotIn(password, str(event.detail))

    def test_password_view_is_logged_without_password(self):
        _report, version = self._report_with_version()
        distribution, password = self._distribute(version)
        _login_client(self.client, "rep_head")
        response = self.client.get(reverse("reports:distribution_password", args=[distribution.pk]))
        self.assertEqual(response.status_code, 200)
        event = AuditEvent.objects.get(event_code="distribution_password_viewed", object_id=str(distribution.pk))
        self.assertNotIn(password, str(event.detail))

    def test_password_view_fails_closed_when_audit_fails(self):
        _report, version = self._report_with_version()
        distribution, password = self._distribute(version)
        _login_client(self.client, "rep_head")
        with patch("apps.reports.views.record", side_effect=AUDIT_DOWN):
            with self.assertRaises(RuntimeError):
                self.client.get(reverse("reports:distribution_password", args=[distribution.pk]))
