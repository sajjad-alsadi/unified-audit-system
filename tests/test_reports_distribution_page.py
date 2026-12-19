"""صفحة كلمة مرور التوزيع (`reports:distribution_password`): تثبيت سلوكها قبل ترحيلها إلى `layouts/detail.html` (P4-د1).

المصفوفة تستثنيها (تحتاج توزيعاً بملف PDF وكلمة مرور مشفّرة) ولا اختبار عرض سابق لها، فتُثبَّت هنا: الصلاحية على الخادم، وعرض بيانات التوزيع
وكلمة المرور، ورابط التنزيل بلا تعزيز (`hx-boost=false`) لأنه ملف، ورابط العودة إلى التقرير.
"""
from io import BytesIO

from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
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


class DistributionPasswordPageTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        make_user("auditor1", "auditor")
        make_user("watcher", "viewer")
        report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, report_number=1, created_by=self.head
        )
        version = ReportVersion(report=report, version_no=1, created_by=self.head)
        version.file.save("v1.pdf", BytesIO(b"%PDF-1.4 test"), save=True)
        self.report = report
        self.distribution, self.password = distribution_service.create_distribution(
            version=version,
            recipient_entity=RecipientEntity.COMPLIANCE,
            distributed_on="2026-01-01",
            channel="تسليم مباشر",
            created_by=self.head,
        )
        self.url = reverse("reports:distribution_password", args=[self.distribution.pk])

    def _login(self, username):
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        user = User.objects.get(username=username)
        if not user.mfa_enabled:
            enable_mfa(user)
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})

    def test_distributor_sees_details_password_and_links(self):
        self._login("chief")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "كلمة مرور التوزيع")
        self.assertContains(response, self.distribution.get_recipient_entity_display())
        self.assertContains(response, f"<code>{self.password}</code>", html=True)
        self.assertContains(response, "2026/01/01")
        download = reverse("reports:distribution_download", args=[self.distribution.pk])
        self.assertRegex(response.content.decode(), rf'<a[^>]*hx-boost="false"[^>]*href="{download}"')
        self.assertContains(response, reverse("reports:report_detail", args=[self.report.pk]))
        self.assertEqual(response.content.decode().count("<h1"), 1)

    def test_password_page_is_not_cacheable(self):
        self._login("chief")
        self.assertIn("no-store", self.client.get(self.url)["Cache-Control"])

    def test_page_is_forbidden_without_the_distribute_permission(self):
        for username in ("auditor1", "watcher"):
            with self.subTest(user=username):
                self._login(username)
                response = self.client.get(self.url)
                self.assertEqual(response.status_code, 403)
                self.assertNotContains(response, self.password, status_code=403)
