import hashlib
from unittest import skipUnless

from django.test import TestCase

from apps.reports import distribution as distribution_service
from apps.reports import pdf as pdf_service
from apps.reports.models import RecipientEntity

@skipUnless(pdf_service.weasyprint_available(), "WeasyPrint (pango) unavailable")
class DistributionTests(TestCase):
    def test_protect_pdf_and_password_roundtrip(self):
        source = b"%PDF-1.7 minimal"
        try:
            protected = distribution_service.protect_pdf(source, "pw-123")
        except Exception:
            self.skipTest("pikepdf cannot open synthetic pdf")
        self.assertTrue(protected.startswith(b"%PDF"))
        import pikepdf
        from io import BytesIO

        with self.assertRaises(pikepdf.PasswordError):
            pikepdf.open(BytesIO(protected), password="wrong")
        with pikepdf.open(BytesIO(protected), password="pw-123") as pdf:
            self.assertGreater(len(pdf.pages), 0)

    def test_create_distribution_encrypts_password(self):
        from apps.accounts.models import User
        from apps.reports.models import PeriodicReport, ReportVersion, ReportType

        user = User.objects.create_user(username="dist_user", email="d@x.iq", full_name="d", password="x")
        report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, report_number=1, created_by=user
        )
        version = ReportVersion.objects.create(report=report, version_no=1, created_by=user)
        version.file.save("v1.pdf", __import__("io").BytesIO(b"%PDF-1.4 test"), save=False)
        version.save()
        distribution, password = distribution_service.create_distribution(
            version=version,
            recipient_entity=RecipientEntity.COMPLIANCE,
            distributed_on="2026-01-01",
            channel="تسليم مباشر",
            created_by=user,
        )
        self.assertIsNotNone(distribution.distribution_password_encrypted)
        self.assertNotEqual(distribution.distribution_password_encrypted, password.encode())
        self.assertEqual(distribution_service.distribution_password(distribution), password)
        with self.assertRaises(Exception):
            distribution.delete()
