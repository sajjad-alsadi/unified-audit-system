"""تنزيل نسخة التقرير الموزَّعة (`reports:distribution_download`) حين يكون ملف النسخة المخزَّن تالفاً أو مفقوداً (0.6.2).

قبل الإصلاح كان `pikepdf.PdfError` يخرج كخطأ 500 بصفحة تتبّع؛ والمطلوب: رفض مغلق (لا ملف يخرج)، ورسالة مفهومة
بلا رموز داخلية ولا كلمة المرور، وحدث تدقيق `distribution_download_failed` داخل نفس المعاملة (AGENTS §5).
"""
import os
import shutil
import tempfile
from io import BytesIO
from unittest import mock

import pikepdf
from django.test import override_settings
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.reports import distribution as distribution_service
from apps.reports.models import PeriodicReport
from apps.reports.models import RecipientEntity
from apps.reports.models import ReportType
from apps.reports.models import ReportVersion

from tests.base import BaseUserTestCase
from tests.base import TEST_PASSWORD
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _valid_pdf_bytes():
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(72, 72))
    buffer = BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()


class DistributionDownloadTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        make_user("auditor1", "auditor")
        self.report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, report_number=1, created_by=self.head
        )

    def _distribution(self, content):
        version = ReportVersion(report=self.report, version_no=1, created_by=self.head)
        version.file.save("v1.pdf", BytesIO(content), save=True)
        distribution, password = distribution_service.create_distribution(
            version=version,
            recipient_entity=RecipientEntity.COMPLIANCE,
            distributed_on="2026-01-01",
            channel="تسليم مباشر",
            created_by=self.head,
        )
        self.password = password
        return distribution

    def _login(self, username):
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        user = User.objects.get(username=username)
        if not user.mfa_enabled:
            enable_mfa(user)
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})

    def _download(self, distribution, **extra):
        return self.client.get(reverse("reports:distribution_download", args=[distribution.pk]), **extra)

    def test_valid_source_still_downloads_protected(self):
        distribution = self._distribution(_valid_pdf_bytes())
        self._login("chief")
        response = self._download(distribution)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        with self.assertRaises(pikepdf.PasswordError):
            pikepdf.open(BytesIO(response.content))
        with pikepdf.open(BytesIO(response.content), password=self.password) as pdf:
            self.assertGreaterEqual(len(pdf.pages), 1)
        self.assertFalse(AuditEvent.objects.filter(event_code="distribution_download_failed").exists())

    def test_damaged_source_is_refused_cleanly_not_a_server_error(self):
        distribution = self._distribution(b"%PDF-1.4 test")
        self._login("chief")
        response = self._download(distribution, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain[-1][0], reverse("reports:report_detail", args=[self.report.pk]))
        self.assertNotEqual(response["Content-Type"], "application/pdf")
        shown = [str(message) for message in response.context["messages"]]
        self.assertEqual(len(shown), 1)
        self.assertNotIn(self.password, shown[0])
        self.assertNotIn("PdfError", shown[0])

    def test_damaged_source_failure_is_audited_with_context_but_no_secret(self):
        distribution = self._distribution(b"")
        self._login("chief")
        self._download(distribution)
        event = AuditEvent.objects.get(event_code="distribution_download_failed")
        self.assertEqual(event.username_snapshot, "chief")
        self.assertEqual(event.object_id, str(distribution.pk))
        self.assertEqual(event.detail.get("reason"), "invalid_pdf")
        self.assertEqual(event.detail.get("report_id"), str(self.report.pk))
        self.assertNotIn(self.password, str(event.detail))

    def test_missing_file_on_disk_is_refused_and_audited(self):
        distribution = self._distribution(_valid_pdf_bytes())
        distribution.version.file.close()
        os.remove(distribution.version.file.path)
        self._login("chief")
        response = self._download(distribution)
        self.assertEqual(response.status_code, 302)
        event = AuditEvent.objects.get(event_code="distribution_download_failed")
        self.assertEqual(event.detail.get("reason"), "file_missing")

    def test_forbidden_user_is_refused_before_the_file_is_touched_and_not_audited(self):
        distribution = self._distribution(b"%PDF-1.4 test")
        self._login("auditor1")
        response = self._download(distribution)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AuditEvent.objects.filter(event_code="distribution_download_failed").exists())

    def test_failure_path_fails_closed_when_the_audit_record_fails(self):
        distribution = self._distribution(b"%PDF-1.4 test")
        self._login("chief")
        with mock.patch("apps.reports.views.record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                self._download(distribution)

    def test_failure_event_has_a_human_label(self):
        from apps.auditlog.labels import event_label

        self.assertNotEqual(str(event_label("distribution_download_failed")), "distribution_download_failed")
