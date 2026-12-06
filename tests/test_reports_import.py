import csv
import tempfile
from datetime import date
from pathlib import Path

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement
from apps.engagements.models import next_sequence
from apps.findings.models import Finding
from apps.planning.models import AnnualPlan
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.reports import importer
from apps.reports.models import ImportState
from apps.reports.models import ReportImportBatch
from apps.universe.models import AuditableEntity
from apps.accounts.models import User
from tests.base import TEST_PASSWORD
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _csv_path(rows):
    handle = tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False, encoding="utf-8", newline="")
    writer = csv.writer(handle)
    writer.writerow([label for _, label in importer.TEMPLATE_COLUMNS])
    writer.writerows(rows)
    handle.close()
    return Path(handle.name)


class ReportImportBase(TestCase):
    def setUp(self):
        self.head = make_user("imp_head", role_code="head")
        self.supervisor = make_user("imp_sup", role_code="supervisor")
        plan = AnnualPlan.objects.create(year=2026, title_ar="الخطة السنوية", created_by=self.head)
        plan.status = "internally_approved"
        plan.internal_approved_at = __import__("django.utils.timezone", fromlist=["now"]).now()
        plan.internal_approved_by = self.head
        plan.save()
        plan.external_decision_date = date(2026, 1, 15)
        plan.external_decision_ref = "قرار الإدارة العليا"
        plan.external_decision_recorded_by = self.head
        plan.external_decision_recorded_at = __import__("django.utils.timezone", fromlist=["now"]).now()
        plan.status = "effective"
        plan.save()
        item = PlanItem.objects.create(
            annual_plan=plan,
            sequence=1,
            activity_name="تدقيق حوكمة تقنية المعلومات",
            quarter="q2",
            linked_entity=AuditableEntity.objects.create(name_ar="قسم تقنية المعلومات", entity_type="department"),
            audit_type="technical",
            audit_method="desk",
            mandatory_reference=MandatoryReference.objects.get(code="iso_27001"),
            planned_hours=120,
            created_by=self.head,
            updated_by=self.head,
        )
        self.engagement = Engagement.objects.create(
            engagement_year=2025,
            sequence=next_sequence(2025),
            quarter="q1",
            plan_item=item,
            division="financial_audit",
            title_ar="مهمة تاريخية للترحيل",
            linked_entity=item.linked_entity,
            engagement_type="technical",
            audit_method="desk",
            planned_hours=120,
            lead_supervisor=self.supervisor,
            created_by=self.head,
            updated_by=self.head,
        )

    def _valid_row(self):
        return [
            self.engagement.engagement_number,
            "1",
            "ملاحظة تاريخية مستوردة",
            "الواقع",
            "السبب",
            "الأثر",
            "التوصية",
            "operating_deficiency",
            "likely",
            "high",
            "internal_audit",
            "infosec",
            "closed",
            "2025-02-01",
            "2025-06-01",
            "no",
        ]

    def test_template_generation(self):
        out = Path(tempfile.mkdtemp()) / "template.csv"
        importer.write_template(out, "csv")
        with open(out, encoding="utf-8-sig") as handle:
            header = next(csv.reader(handle))
        self.assertEqual(len(header), len(importer.TEMPLATE_COLUMNS))

    def test_preview_reports_errors_and_writes_nothing(self):
        path = _csv_path([["مهمة-غير-موجودة", "1", "عنوان", "w", "c", "e", "r", "x", "x", "x", "x", "x", "x", "bad-date", "", "maybe"]])
        try:
            batch, parsed = importer.preview_batch(path, self.head)
        finally:
            path.unlink()
        self.assertEqual(batch.rows_total, 1)
        self.assertEqual(batch.rows_failed, 1)
        self.assertGreater(len(parsed[0]["errors"]), 0)
        self.assertEqual(Finding.objects.count(), 0)
        self.assertTrue(AuditEvent.objects.filter(event_code="report_import_previewed").exists())

    def test_commit_creates_historical_finding_then_idempotent(self):
        path = _csv_path([self._valid_row()])
        try:
            batch, parsed = importer.preview_batch(path, self.head)
        finally:
            path.unlink()
        self.assertEqual(batch.rows_failed, 0)
        created, updated = importer.commit_batch(batch, self.head)
        self.assertEqual((created, updated), (1, 0))
        finding = Finding.objects.get(engagement=self.engagement, finding_number="1")
        self.assertEqual(finding.status, "closed")
        self.assertEqual(timezone.localtime(finding.opened_at).date(), date(2025, 2, 1))
        self.assertEqual(timezone.localtime(finding.closed_at).date(), date(2025, 6, 1))
        self.assertEqual(finding.severity, "high")

        path2 = _csv_path([self._valid_row()])
        try:
            batch2, _ = importer.preview_batch(path2, self.head)
        finally:
            path2.unlink()
        created2, updated2 = importer.commit_batch(batch2, self.head)
        self.assertEqual((created2, updated2), (0, 1))
        self.assertEqual(Finding.objects.filter(engagement=self.engagement, finding_number="1").count(), 1)
        self.assertTrue(AuditEvent.objects.filter(event_code="report_import_committed").exists())

    def test_commit_rejected_batch_raises(self):
        path = _csv_path([self._valid_row()])
        try:
            batch, _ = importer.preview_batch(path, self.head)
        finally:
            path.unlink()
        importer.reject_batch(batch, self.head)
        self.assertEqual(batch.state, ImportState.REJECTED)
        with self.assertRaises(ValidationError):
            importer.commit_batch(batch, self.head)
        self.assertTrue(AuditEvent.objects.filter(event_code="report_import_rejected").exists())

    def test_invalid_template_rejected(self):
        handle = tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False, encoding="utf-8", newline="")
        csv.writer(handle).writerow(["عمود", "غريب"])
        handle.close()
        with self.assertRaises(ValidationError):
            importer.parse_file(Path(handle.name))


def _login_client(client, username):
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class ImportScreenTests(ReportImportBase):
    def setUp(self):
        super().setUp()
        from io import StringIO
        from django.core.management import call_command
        call_command("seed_roles", stdout=StringIO())

    def test_dashboard_and_batch_page_render(self):
        self.c = self.client
        _login_client(self.c, "imp_head")
        response = self.c.get(reverse("reports:import_dashboard"))
        self.assertEqual(response.status_code, 200)
        batch = ReportImportBatch.objects.create(created_by=self.head, state=ImportState.PREVIEWED, rows_total=1, rows_ok=1, rows_failed=0)
        response = self.c.get(f"/reports/import/{batch.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "التزام صريح بالدفعة")
        response = self.c.get(f"/en/reports/import/{batch.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Explicit batch commitment")

    def test_upload_rejects_non_template_extension(self):
        self.c = self.client
        _login_client(self.c, "imp_head")
        handle = tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8")
        handle.write("not a template")
        handle.close()
        with open(handle.name, "rb") as upload:
            response = self.c.post(reverse("reports:import_upload"), {"source_file": upload})
        Path(handle.name).unlink()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ReportImportBatch.objects.count(), 0)

    def test_upload_preview_commit_via_screen(self):
        self.c = self.client
        _login_client(self.c, "imp_head")
        path = _csv_path([self._valid_row()])
        with open(path, "rb") as upload:
            response = self.c.post(reverse("reports:import_upload"), {"source_file": upload})
        path.unlink()
        self.assertEqual(response.status_code, 302)
        batch = ReportImportBatch.objects.order_by("-created_at").first()
        self.assertEqual(batch.state, ImportState.PREVIEWED)
        response = self.c.post(reverse("reports:import_commit", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.state, ImportState.COMMITTED)
        self.assertEqual(Finding.objects.count(), 1)
        self.c.post(reverse("reports:import_reject", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.state, ImportState.COMMITTED)

    def test_import_permission_denied_without_role(self):
        make_user("imp_no_role", role_code="auditee")
        self.c = self.client
        _login_client(self.c, "imp_no_role")
        response = self.c.get(reverse("reports:import_dashboard"))
        self.assertEqual(response.status_code, 403)
