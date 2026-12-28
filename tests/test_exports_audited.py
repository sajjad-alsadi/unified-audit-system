"""كل ملف يخرج من النظام حدث تدقيق (tasks/plan-remaining-work.md S3 + §8.2).

الملفات الصادرة: تقرير PDF ونسخة التوزيع الناجحة وصادرات XLSX الست. القاعدة (كـ`evidence_downloaded`):
الحدث يُسجَّل بعد فحص الصلاحية وقبل إرجاع الملف، وفشل التسجيل يفشل الطلب فلا ملف يخرج، والمرفوض لا يُسجَّل،
ولا محتوى ملف ولا كلمة مرور في التفاصيل. (تصدير السجل الدوري وتقرير السلف مغطيان في اختباراتهما.)
"""
import ast
import shutil
import tempfile
from io import BytesIO
from pathlib import Path
from unittest import mock

import pikepdf
from django.test import override_settings
from django.urls import resolve, reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.reports import distribution as distribution_service
from apps.reports.models import PeriodicReport, RecipientEntity, ReportType, ReportVersion
from tests.base import BaseUserTestCase, TEST_PASSWORD, enable_mfa, make_user, totp_now

REPO_ROOT = Path(__file__).resolve().parents[1]


def _pdf_bytes():
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(72, 72))
    buffer = BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()


class ExportAuditTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        SeedRoles().handle()
        self.head = make_user("chief", "head")
        self.auditor = make_user("auditor1", "auditor")
        self.viewer = make_user("watcher", "viewer")
        self.report = PeriodicReport.objects.create(
            report_type=ReportType.QUARTERLY, period_year=2026, report_number=1, created_by=self.head
        )

    def _login(self, username):
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        user = User.objects.get(username=username)
        if not user.mfa_enabled:
            enable_mfa(user)
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})

    def _distribution(self):
        version = ReportVersion(report=self.report, version_no=1, created_by=self.head)
        version.file.save("v1.pdf", BytesIO(_pdf_bytes()), save=True)
        distribution, password = distribution_service.create_distribution(
            version=version, recipient_entity=RecipientEntity.COMPLIANCE, distributed_on="2026-01-01",
            channel="تسليم مباشر", created_by=self.head,
        )
        self.password = password
        return distribution

    # (اسم الحدث، اسم المسار، المستخدم، معاملات الرابط، ما يُرفَض به)
    def cases(self):
        return [
            ("plan_exported", "planning:plan_export", "chief", [], "watcher"),
            ("my_tasks_exported", "tasks:my_tasks_export", "auditor1", [], None),
            ("entity_exported", "universe:entity_export", "chief", [], "watcher"),
            ("followup_exported", "findings:followup_export", "chief", [], "auditor1"),
            ("kpi_exported", "reports:kpi_export", "chief", [], "auditor1"),
            ("log_exported", "auditlog:export", "chief", [], "auditor1"),
        ]

    def test_each_xlsx_export_records_one_event_with_row_count_and_no_content(self):
        for code, route, username, args, _denied in self.cases():
            with self.subTest(route=route):
                before = AuditEvent.objects.filter(event_code=code).count()
                self._login(username)
                response = self.client.get(reverse(route, args=args))
                self.assertEqual(response.status_code, 200, route)
                events = AuditEvent.objects.filter(event_code=code)
                self.assertEqual(events.count(), before + 1, f"{route}: حدث واحد لكل تصدير")
                event = events.latest("created_at")
                self.assertEqual(event.username_snapshot, username)
                self.assertIn("rows", event.detail)
                self.assertNotIn("password", str(event.detail).lower())

    def test_denied_export_records_no_event(self):
        make_user("sysadmin1", "sysadmin")
        make_user("auditee1", "auditee")
        denials = 0
        for code, route, _user, args, _denied in self.cases():
            before = AuditEvent.objects.filter(event_code=code).count()
            for username in ("watcher", "auditor1", "sysadmin1", "auditee1"):
                with self.subTest(route=route, user=username):
                    self._login(username)
                    response = self.client.get(reverse(route, args=args))
                    if response.status_code == 403:
                        denials += 1
                        self.assertEqual(AuditEvent.objects.filter(event_code=code).count(), before)
                    else:
                        before = AuditEvent.objects.filter(event_code=code).count()  # دور مسموح له: حدثه مشروع
        self.assertGreaterEqual(denials, 6, "يجب أن يُرفض دور واحد على الأقل لكل مسار تقريباً")

    def test_xlsx_export_fails_closed_when_recording_fails(self):
        for code, route, username, args, _denied in self.cases():
            with self.subTest(route=route):
                self._login(username)
                with mock.patch("apps.core.export.record", side_effect=RuntimeError("audit down")), mock.patch(
                    "apps.reports.views.record", side_effect=RuntimeError("audit down")
                ):
                    with self.assertRaises(RuntimeError):
                        self.client.get(reverse(route, args=args))

    def test_report_pdf_view_is_audited_and_fails_closed(self):
        self._login("chief")
        # معاينة نوع بلا قالب PDF رسمي ممنوعة (م-43)؛ يُفترض القالب هنا لاختبار التسجيل وحده.
        with mock.patch("apps.reports.views.pdf_service.render_report_pdf_bytes", return_value=_pdf_bytes()), mock.patch(
            "apps.reports.views.pdf_service.has_pdf_template", return_value=True
        ):
            response = self.client.get(reverse("reports:report_pdf", args=[self.report.pk]))
            self.assertEqual(response.status_code, 200)
            event = AuditEvent.objects.get(event_code="report_pdf_viewed")
            self.assertEqual(event.object_id, str(self.report.pk))
            with mock.patch("apps.reports.views.record", side_effect=RuntimeError("audit down")):
                with self.assertRaises(RuntimeError):
                    self.client.get(reverse("reports:report_pdf", args=[self.report.pk]))
        make_user("auditee1", "auditee")
        self._login("auditee1")
        before = AuditEvent.objects.filter(event_code="report_pdf_viewed").count()
        self.assertEqual(self.client.get(reverse("reports:report_pdf", args=[self.report.pk])).status_code, 403)
        self.assertEqual(AuditEvent.objects.filter(event_code="report_pdf_viewed").count(), before)

    def test_successful_distribution_download_is_audited_without_password_and_fails_closed(self):
        distribution = self._distribution()
        self._login("chief")
        url = reverse("reports:distribution_download", args=[distribution.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        event = AuditEvent.objects.get(event_code="distribution_downloaded")
        self.assertEqual(event.object_id, str(distribution.pk))
        self.assertEqual(event.detail.get("recipient_entity"), RecipientEntity.COMPLIANCE)
        self.assertNotIn(self.password, str(event.detail))
        with mock.patch("apps.reports.views.record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                self.client.get(url)


class ExportGuardTests(BaseUserTestCase):
    """حارس بنيوي: لا مصدِّر جديد بلا تدقيق."""

    # المستوى: الوحدة (ملف). وحدة تبني مصنّفاً خارج apps/core/export.py يجب أن تسجّل حدثاً في الوحدة نفسها.
    # (يغطي بناء المصنّف في دالة مساعدة يستدعيها عرض يسجّل، كما في تقرير السلف؛ وتحرس الدوالُّ العروضَ في الاختبار التالي.)
    ALLOWED_UNAUDITED_MODULES = set()

    def _workbook_modules(self):
        found = {}
        for path in sorted((REPO_ROOT / "apps").rglob("*.py")):
            rel = path.relative_to(REPO_ROOT).as_posix()
            if "migrations" in path.parts or rel == "apps/core/export.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            calls = {
                getattr(c.func, "attr", None) or getattr(c.func, "id", None)
                for c in ast.walk(tree) if isinstance(c, ast.Call)
            }
            if "Workbook" in calls:
                found[rel] = bool(calls & {"record", "_record", "xlsx_response"})
        return found

    def test_every_module_building_a_workbook_records_an_event(self):
        modules = self._workbook_modules()
        self.assertTrue(modules, "الحارس لا يرى أي وحدة تبني مصنّفات: تحقق من الاستخراج")
        offenders = [rel for rel, records in modules.items() if not records and rel not in self.ALLOWED_UNAUDITED_MODULES]
        self.assertEqual(offenders, [], "وحدة تبني مصنّفاً ولا تسجّل حدثاً (استعمل xlsx_response أو سجّل صراحةً)")

    def test_every_download_route_records_an_audit_event(self):
        from tests.ui.route_kinds import ROUTE_KINDS

        # template_versions.preview تسجّل حدثها داخلها (tests/test_correspondence_templates.py)
        recording = ("record(", "record_access(", "xlsx_response(", "template_versions.preview(", "outgoing.preview_letter(")
        missing = [
            name for name, kind in sorted(ROUTE_KINDS.items())
            if kind == "download" and not any(t in self._source(self._view(name)) for t in recording)
        ]
        self.assertEqual(missing, [], "مسار تنزيل بلا حدث تدقيق")

    def _view(self, name):
        import uuid
        from django.urls import NoReverseMatch

        for args in ([], [uuid.uuid4()], [uuid.uuid4(), uuid.uuid4()]):
            try:
                return resolve(reverse(name, args=args)).func
            except NoReverseMatch:
                continue
        self.fail(f"تعذّر حلّ المسار {name}")

    def _source(self, view):
        import inspect

        view = inspect.unwrap(view)
        return inspect.getsource(view)
