import hashlib

from django.test import TestCase

from apps.reports import distribution as distribution_service
from apps.reports.models import RecipientEntity


class GeneratePasswordTests(TestCase):
    def test_password_is_urlsafe_and_unique(self):
        first = distribution_service.generate_distribution_password()
        second = distribution_service.generate_distribution_password()
        self.assertGreaterEqual(len(first), 16)
        self.assertNotEqual(first, second)

class DistributionTests(TestCase):
    def test_protect_pdf_and_password_roundtrip(self):
        import pikepdf

        blank = pikepdf.new()
        blank.add_blank_page(page_size=(72, 72))
        buffer = __import__("io").BytesIO()
        blank.save(buffer)
        source = buffer.getvalue()
        protected = distribution_service.protect_pdf(source, "pw-123")
        self.assertTrue(protected.startswith(b"%PDF"))
        import pikepdf
        from io import BytesIO

        with self.assertRaises(pikepdf.PasswordError):
            pikepdf.open(BytesIO(protected), password="wrong")
        with pikepdf.open(BytesIO(protected), password="pw-123") as pdf:
            self.assertGreater(len(pdf.pages), 0)
            self.assertFalse(pdf.allow.modify_other)
            self.assertFalse(pdf.allow.modify_assembly)

    def test_create_distribution_encrypts_password(self):
        from apps.accounts.models import User
        from apps.reports.models import PeriodicReport, ReportVersion, ReportType

        user = User.objects.create_user(username="dist_user", email="d@x.iq", full_name="d", password="x")
        report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, report_number=1, created_by=user
        )
        version = ReportVersion(report=report, version_no=1, created_by=user)
        version.file.save("v1.pdf", __import__("io").BytesIO(b"%PDF-1.4 test"), save=True)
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
