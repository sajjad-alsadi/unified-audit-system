"""م-36: المحتوى المعتمد يُجمَّد بلقطة عند الاعتماد ويُصدر منها، والتصحيح بسبب إلزامي وقابل للتكرار."""
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.urls import reverse

from apps.auditlog.models import AuditEvent
from apps.findings.models import Finding, Status
from apps.reports import pdf as pdf_service
from apps.reports.models import LEGACY_TEMPLATE, PeriodicReport, ReportState, ReportType
from tests.base import REPORT_DETAILS, make_user
from tests.test_review_fix_reports import ReportFixBase, _login_client

MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"


class FrozenContentTests(ReportFixBase):
    def setUp(self):
        super().setUp()
        make_user("rep_deputy", "head", head_title="deputy")
        self.finding = self._make_finding(finding_number=1, status=Status.APPROVED, title_ar="عنوان وقت الاعتماد")
        self.report = PeriodicReport.objects.create(
            report_type=ReportType.ENGAGEMENT_RESULTS,
            engagement=self.engagement,
            period_year=2026,
            report_number=1,
            created_by=self.auditor,
            **REPORT_DETAILS,
        )
        PeriodicReport.objects.filter(pk=self.report.pk).update(
            state=ReportState.UNDER_REVIEW, reviewed_by=self.supervisor
        )
        self.rendered = []

        def fake_html_to_pdf(html):
            self.rendered.append(html)
            return MINIMAL_PDF

        patcher = patch("apps.reports.pdf.html_to_pdf", side_effect=fake_html_to_pdf)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _approve(self):
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_approve", args=[self.report.pk]))
        self.report.refresh_from_db()

    def _correct(self, reason):
        """يقدّمه المدير ويعتمده معاونه (docs/specs/reporting.md §2.8)."""
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_correct", args=[self.report.pk]), {"reason": reason})
        _login_client(self.client, "rep_deputy")
        self.client.post(reverse("reports:correction_approve", args=[self.report.corrections.get(status="pending").pk]))

    def test_approval_stores_snapshot_and_fingerprint(self):
        self._approve()
        self.assertEqual(self.report.state, ReportState.APPROVED)
        self.assertEqual(self.report.approved_content["findings"][0]["title"], "عنوان وقت الاعتماد")
        self.assertEqual(self.report.approved_content_sha256, pdf_service.snapshot_sha256(self.report.approved_content))
        event = AuditEvent.objects.get(event_code="report_approved", object_id=str(self.report.pk))
        self.assertEqual(event.detail["content_sha256"], self.report.approved_content_sha256)

    def test_issue_renders_approved_snapshot_not_live_data(self):
        self._approve()
        Finding.objects.filter(pk=self.finding.pk).update(title_ar="عنوان عُدِّل بعد الاعتماد")
        self.client.post(reverse("reports:report_issue", args=[self.report.pk]))
        self.report.refresh_from_db()
        self.assertEqual(self.report.state, ReportState.ISSUED)
        self.assertIn("عنوان وقت الاعتماد", self.rendered[-1])
        self.assertNotIn("عنوان عُدِّل بعد الاعتماد", self.rendered[-1])
        version = self.report.versions.get()
        self.assertEqual(version.content_sha256, self.report.approved_content_sha256)
        event = AuditEvent.objects.get(event_code="report_issued", object_id=str(self.report.pk))
        self.assertEqual(event.detail["content_sha256"], self.report.approved_content_sha256)
        self.assertEqual(event.detail["content_frozen_at"], "approval")

    def test_approved_snapshot_is_write_once(self):
        self._approve()
        self.report.approved_content = {"findings": []}
        with self.assertRaises(ValidationError):
            self.report.save()

    def test_tampered_snapshot_blocks_issue(self):
        self._approve()
        content = dict(self.report.approved_content)
        content["findings"] = []
        if connection.vendor == "postgresql":
            # على PostgreSQL يمنع مشغّل ن-13 العبث أصلاً؛ فحص البصمة عند الإصدار خط الدفاع الثاني (يُختبر على SQLite).
            with self.assertRaises(DatabaseError):
                with transaction.atomic():
                    PeriodicReport.objects.filter(pk=self.report.pk).update(approved_content=content)
            return
        PeriodicReport.objects.filter(pk=self.report.pk).update(approved_content=content)
        self.client.post(reverse("reports:report_issue", args=[self.report.pk]))
        self.report.refresh_from_db()
        self.assertEqual(self.report.state, ReportState.APPROVED)
        self.assertEqual(self.report.versions.count(), 0)

    def test_correction_requires_reason_and_can_repeat(self):
        self._approve()
        self.client.post(reverse("reports:report_issue", args=[self.report.pk]))
        response = self.client.post(reverse("reports:report_correct", args=[self.report.pk]), {"reason": "  "})
        self.assertEqual(response.status_code, 302)
        self.report.refresh_from_db()
        self.assertEqual(self.report.state, ReportState.ISSUED)
        self.assertEqual(self.report.versions.count(), 1)

        Finding.objects.filter(pk=self.finding.pk).update(title_ar="عنوان مصحَّح")
        self._correct("تصويب خطأ في العنوان")
        self.report.refresh_from_db()
        self.assertEqual(self.report.state, ReportState.CORRECTED)
        v2 = self.report.versions.get(version_no=2)
        self.assertEqual(v2.correction_reason, "تصويب خطأ في العنوان")
        self.assertIn("عنوان مصحَّح", self.rendered[-1])
        event = AuditEvent.objects.get(event_code="report_corrected", object_id=str(self.report.pk))
        self.assertEqual(event.detail["reason"], "تصويب خطأ في العنوان")

        self._correct("تصويب ثانٍ")
        self.report.refresh_from_db()
        self.assertEqual(self.report.versions.count(), 3)

    def test_correction_reason_is_immutable_on_version(self):
        self._approve()
        self.client.post(reverse("reports:report_issue", args=[self.report.pk]))
        self._correct("سبب")
        version = self.report.versions.get(version_no=2)
        version.correction_reason = "سبب آخر"
        with self.assertRaises(ValidationError):
            version.save()

    def test_legacy_approved_report_without_snapshot_is_issued_and_flagged(self):
        self.report = PeriodicReport(
            report_type=ReportType.ENGAGEMENT_RESULTS, engagement=self.engagement, period_year=2026, report_number=90,
            state=ReportState.APPROVED, created_by=self.auditor, approved_by=self.head, template_family=LEGACY_TEMPLATE, **REPORT_DETAILS,
        )
        PeriodicReport.objects.bulk_create([self.report])
        _login_client(self.client, "rep_head")
        self.client.post(reverse("reports:report_issue", args=[self.report.pk]))
        self.report.refresh_from_db()
        self.assertEqual(self.report.state, ReportState.ISSUED)
        event = AuditEvent.objects.get(event_code="report_issued", object_id=str(self.report.pk))
        self.assertEqual(event.detail["content_frozen_at"], "issue")
