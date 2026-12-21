import csv
import tempfile
from datetime import date
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone, translation

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.engagements.models import Engagement, next_sequence
from apps.findings.models import Finding, RootCauseCategory
from apps.planning.models import AnnualPlan, MandatoryReference, PlanItem
from apps.reports import importer
from apps.reports.models import ImportState, ReportImportBatch
from apps.universe.models import AuditableEntity
from tests.base import TEST_PASSWORD, enable_mfa, make_user, totp_now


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

    def _row_by_dict(self, base, **overrides):
        row = list(base)
        keys = [key for key, _ in importer.TEMPLATE_COLUMNS]
        for key, value in overrides.items():
            row[keys.index(key)] = value
        return row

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
            "procedures",
        ]

    def test_template_generation(self):
        out = Path(tempfile.mkdtemp()) / "template.csv"
        importer.write_template(out, "csv")
        with open(out, encoding="utf-8-sig") as handle:
            header = next(csv.reader(handle))
        self.assertEqual(len(header), len(importer.TEMPLATE_COLUMNS))

    def test_preview_reports_errors_and_writes_nothing(self):
        path = _csv_path([["مهمة-غير-موجودة", "1", "عنوان", "w", "c", "e", "r", "x", "x", "x", "x", "x", "x", "bad-date", "", "maybe", "x"]])
        try:
            batch, parsed = importer.preview_batch(path.open("rb"), self.head)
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
            batch, parsed = importer.preview_batch(path.open("rb"), self.head)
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
            batch2, _ = importer.preview_batch(path2.open("rb"), self.head)
        finally:
            path2.unlink()
        created2, updated2 = importer.commit_batch(batch2, self.head)
        self.assertEqual((created2, updated2), (0, 1))
        self.assertEqual(Finding.objects.filter(engagement=self.engagement, finding_number="1").count(), 1)
        self.assertTrue(AuditEvent.objects.filter(event_code="report_import_committed").exists())

    def test_commit_rejected_batch_raises(self):
        path = _csv_path([self._valid_row()])
        try:
            batch, _ = importer.preview_batch(path.open("rb"), self.head)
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
            importer.parse_file(open(handle.name, "rb"))


class ImporterCoverageTests(ReportImportBase):
    def _xlsx_path(self, rows, include_header=True, extra_columns=()):
        import openpyxl

        workbook = openpyxl.Workbook()
        sheet = workbook.active
        if include_header:
            sheet.append([label for _, label in importer.TEMPLATE_COLUMNS] + list(extra_columns))
        for row in rows:
            sheet.append(row)
        path = Path(tempfile.mkdtemp()) / "rows.xlsx"
        workbook.save(path)
        return path

    def _xlsx_bytes(self, rows, include_header=True):
        path = self._xlsx_path(rows, include_header=include_header)
        content = path.read_bytes()
        path.unlink()
        return content

    def _draft_row(self, finding_number="2"):
        return [
            self.engagement.engagement_number,
            finding_number,
            "ملاحظة مسودة",
            "الواقع",
            "السبب",
            "الأثر",
            "التوصية",
            "design_deficiency",
            "possible",
            "medium",
            "internal_audit",
            "infosec",
            "draft",
            "2025-03-01",
            "",
            "no",
            "procedures",
        ]

    def test_xlsx_template_generation(self):
        out = Path(tempfile.mkdtemp()) / "template.xlsx"
        importer.write_template(out, "xlsx")
        import openpyxl

        sheet = openpyxl.load_workbook(out).active
        self.assertEqual(len(list(sheet.iter_rows(values_only=True))[0]), len(importer.TEMPLATE_COLUMNS))

    def test_xlsx_valid_file_roundtrip(self):
        path = self._xlsx_path([self._valid_row(), self._draft_row()])
        try:
            batch, parsed = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        self.assertEqual((batch.rows_total, batch.rows_ok, batch.rows_failed), (2, 2, 0))
        created, updated = importer.commit_batch(batch, self.head)
        self.assertEqual((created, updated), (2, 0))
        finding = Finding.objects.get(engagement=self.engagement, finding_number="2")
        self.assertEqual(finding.status, "draft")
        self.assertIsNone(finding.closed_at)
        self.assertEqual(timezone.localtime(finding.opened_at).date(), date(2025, 3, 1))

    def test_xlsx_empty_workbook_rejected(self):
        path = self._xlsx_path([], include_header=False)
        try:
            with self.assertRaises(ValidationError):
                importer.parse_file(path.open("rb"))
        finally:
            path.unlink()
        content = self._xlsx_bytes([], include_header=False)
        from io import BytesIO

        with self.assertRaises(ValidationError):
            importer.parse_file(BytesIO(content))
        self.assertEqual(Finding.objects.count(), 0)

    def test_xlsx_via_file_object_and_no_seek_object(self):
        from io import BytesIO

        content = self._xlsx_bytes([self._valid_row()])
        batch, parsed = importer.preview_batch(BytesIO(content), self.head)
        self.assertEqual(batch.rows_ok, 1)
        self.assertTrue(batch.source_file)

        class NoSeekFile:
            name = "rows.xlsx"

            def __init__(self, data):
                self._data = data

            def read(self):
                return self._data

        batch2, _ = importer.preview_batch(NoSeekFile(content), self.head)
        self.assertEqual(batch2.rows_ok, 1)
        self.assertTrue(batch2.source_file)

    def test_csv_via_open_file_object(self):
        path = _csv_path([self._valid_row()])
        try:
            with open(path, "rb") as handle:
                batch, parsed = importer.preview_batch(handle, self.head)
        finally:
            path.unlink()
        self.assertEqual(batch.rows_ok, 1)

    def test_filesystem_path_input_rejected(self):
        path = _csv_path([self._valid_row()])
        try:
            with self.assertRaises(ValidationError):
                importer.preview_batch(str(path), self.head)
            with self.assertRaises(ValidationError):
                importer.parse_file(str(path))
        finally:
            path.unlink()
        self.assertFalse(ReportImportBatch.objects.exists())

    def test_parse_date_variants(self):
        from datetime import datetime

        self.assertIsNone(importer._parse_date(None))
        self.assertIsNone(importer._parse_date(""))
        self.assertEqual(importer._parse_date(datetime(2025, 2, 1, 10, 30)), date(2025, 2, 1))
        self.assertEqual(importer._parse_date(date(2025, 2, 1)), date(2025, 2, 1))
        self.assertEqual(importer._parse_date(" 2025-02-01 "), date(2025, 2, 1))
        with self.assertRaises(ValueError):
            importer._parse_date("01/02/2025")

    def _assert_ar_messages(self, parsed, messages):
        errors = " ".join(parsed[0]["errors"])
        for message in messages:
            self.assertIn(message, errors)

    def test_row_validation_rejection_messages(self):
        base = self._valid_row()
        bad = self._row_by_dict(
            base,
            engagement_number="",
            finding_number="",
            title_ar="",
            finding_type="unknown_type",
            likelihood="unknown_likelihood",
            impact="unknown_impact",
            source="unknown_source",
            risk_category="unknown_category",
            status="unknown_status",
            opened_at="",
            closed_at="2025/13/45",
            is_repeat="maybe",
        )
        path = _csv_path([bad])
        try:
            with translation.override("ar"):
                parsed = importer.parse_file(path.open("rb"))
        finally:
            path.unlink()
        self._assert_ar_messages(
            parsed,
            (
                "رقم المهمة مطلوب",
                "رقم الملاحظة مطلوب",
                "عنوان الملاحظة مطلوب",
                "نوع الملاحظة غير معروف",
                "الاحتمالية غير معروفة",
                "الأثر غير معروف",
                "المصدر غير معروف",
                "فئة الخطر غير معروفة",
                "الحالة غير معروفة",
                "تاريخ الفتح مطلوب",
                "تاريخ الإغلاق غير صالح",
                "حقل المتكررة يقبل yes/no فقط",
            ),
        )

    def test_closed_finding_requires_closed_date(self):
        base = self._valid_row()
        row = self._row_by_dict(base, closed_at="")
        path = _csv_path([row])
        try:
            with translation.override("ar"):
                parsed = importer.parse_file(path.open("rb"))
        finally:
            path.unlink()
        self._assert_ar_messages(parsed, ("تاريخ الإغلاق مطلوب للملاحظة المغلقة",))

    def test_extra_column_is_ignored(self):
        path = self._xlsx_path([self._valid_row()], extra_columns=("عمود إضافي",))
        try:
            batch, parsed = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        self.assertEqual(batch.rows_ok, 1)
        self.assertEqual(parsed[0]["data"]["finding_number"], "1")

    def test_commit_with_failed_rows_raises(self):
        path = _csv_path([self._row_by_dict(self._valid_row(), finding_type="unknown_type")])
        try:
            batch, _ = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        self.assertEqual(batch.rows_failed, 1)
        with self.assertRaises(ValidationError):
            importer.commit_batch(batch, self.head)

    def test_commit_unpreviewed_batch_raises(self):
        batch = ReportImportBatch.objects.create(created_by=self.head, state=ImportState.REJECTED)
        with self.assertRaises(ValidationError):
            importer.commit_batch(batch, self.head)

    def test_commit_approved_finding_marks_historical_import_without_fabricating_approver(self):
        row = self._row_by_dict(self._valid_row(), status="approved", closed_at="")  # م-45: لا تاريخ إغلاق لغير المغلقة
        path = _csv_path([row])
        try:
            batch, _ = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        created, updated = importer.commit_batch(batch, self.head)
        self.assertEqual((created, updated), (1, 0))
        finding = Finding.objects.get(engagement=self.engagement, finding_number="1")
        self.assertEqual(finding.status, "approved")
        self.assertIsNone(finding.approved_by)
        self.assertIsNone(finding.approved_at)
        self.assertTrue(finding.historically_imported)

        batch.state = ImportState.PREVIEWED
        batch.save(update_fields=["state"])
        created2, updated2 = importer.commit_batch(batch, self.head)
        self.assertEqual((created2, updated2), (0, 1))

    def test_import_update_preserves_existing_real_approver(self):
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
        from apps.findings.models import Recommendation

        Recommendation.objects.create(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
        )
        from django.utils import timezone as tz

        from apps.findings.models import Recommendation

        Recommendation.objects.create(
            finding=finding,
            title_ar="تحديث مصفوفة الصلاحيات",
            text_ar="يوصى بتحديث مصفوفة الصلاحيات واعتمادها سنوياً.",
        )
        finding.submitted_at = tz.now()
        finding.submitted_by = self.head
        finding.status = "approved"
        finding.approved_by = self.head
        finding.approved_at = timezone.now()
        finding.save(update_fields=["submitted_at", "submitted_by", "status", "approved_by", "approved_at"])
        self.assertFalse(finding.historically_imported)

        path = _csv_path(
            # الحالة نفسها (approved): الاستيراد يمرّ بمصفوفة الانتقالات، فلا يُغلق ملاحظة معتمدة مباشرة (ع-11).
            [
                self._row_by_dict(
                    self._valid_row(),
                    finding_number=finding.finding_number,
                    statement="الواقع المعدّل",
                    status="approved",
                    closed_at="",
                )
            ]
        )
        try:
            batch, _ = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        created, updated = importer.commit_batch(batch, self.head)
        self.assertEqual((created, updated), (0, 1))
        finding.refresh_from_db()
        self.assertEqual(finding.approved_by, self.head)
        self.assertFalse(finding.historically_imported)
        self.assertEqual(finding.statement, "الواقع المعدّل")

    def test_imported_approved_finding_passes_model_validation(self):
        row = self._row_by_dict(self._valid_row(), status="approved", closed_at="")  # م-45: لا تاريخ إغلاق لغير المغلقة
        path = _csv_path([row])
        try:
            batch, _ = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        importer.commit_batch(batch, self.head)
        finding = Finding.objects.get(engagement=self.engagement, finding_number="1")
        finding.full_clean()
        self.assertTrue(finding.historically_imported)

    def test_imported_draft_finding_not_marked_historical(self):
        row = self._row_by_dict(self._valid_row(), status="draft", closed_at="")  # م-45: لا تاريخ إغلاق لغير المغلقة
        path = _csv_path([row])
        try:
            batch, _ = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        created, _ = importer.commit_batch(batch, self.head)
        self.assertEqual(created, 1)
        finding = Finding.objects.get(engagement=self.engagement, finding_number="1")
        self.assertFalse(finding.historically_imported)
        self.assertIsNone(finding.approved_by)

    def test_duplicate_identifiers_rejected(self):
        path = _csv_path([self._valid_row(), self._row_by_dict(self._valid_row(), statement="الواقع المعدّل")])
        try:
            batch, parsed = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        self.assertEqual(len(parsed), 2)
        with self.assertRaises(ValidationError):
            importer.commit_batch(batch, self.head)
        batch.refresh_from_db()
        self.assertEqual(batch.state, ImportState.PREVIEWED)
        self.assertFalse(Finding.objects.filter(engagement=self.engagement, finding_number="1").exists())


class ImportFindingsExcelCommandTests(ReportImportBase):
    def _call(self, *args):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("import_findings_excel", *args, stdout=out)
        return out.getvalue()

    def test_no_mode_raises(self):
        with self.assertRaises(CommandError):
            self._call()

    def test_template_requires_out(self):
        with self.assertRaises(CommandError):
            self._call("--template", "csv")

    def test_template_csv_and_xlsx(self):
        out_dir = Path(tempfile.mkdtemp())
        csv_out = self._call("--template", "csv", "--out", str(out_dir / "t.csv"))
        self.assertIn("تم توليد القالب", csv_out)
        xlsx_out = self._call("--template", "xlsx", "--out", str(out_dir / "t.xlsx"))
        self.assertIn("تم توليد القالب", xlsx_out)
        self.assertTrue((out_dir / "t.csv").exists())
        self.assertTrue((out_dir / "t.xlsx").exists())

    def test_preview_requires_user(self):
        with self.assertRaises(CommandError):
            self._call("--preview", "whatever.csv")

    def test_preview_unknown_user_raises(self):
        path = _csv_path([self._valid_row()])
        try:
            with self.assertRaises(CommandError):
                self._call("--preview", str(path), "--user", "ghost")
        finally:
            path.unlink()

    def test_preview_reports_rows_and_batch_id(self):
        path = _csv_path([self._valid_row(), self._row_by_dict(self._valid_row(), finding_type="bad")])
        with open(path, "rb") as handle:
            source_bytes = handle.read()
        try:
            with translation.override("ar"):
                output = self._call("--preview", str(path), "--user", self.head.username)
        finally:
            path.unlink()
        self.assertIn("الصفوف: 2", output)
        self.assertIn("فاشلة: 1", output)
        self.assertIn("صف 2", output)
        self.assertIn("نوع الملاحظة غير معروف", output)
        batch = ReportImportBatch.objects.latest("pk")
        self.assertIn(str(batch.pk), output)
        self.assertEqual(batch.state, ImportState.PREVIEWED)
        batch.source_file.seek(0)
        self.assertEqual(batch.source_file.read(), source_bytes)

    def test_commit_requires_user_and_existing_batch(self):
        with self.assertRaises(CommandError):
            self._call("--commit", "1")
        with self.assertRaises(CommandError):
            self._call("--commit", "999999", "--user", self.head.username)

    def test_commit_via_command_creates_findings(self):
        path = _csv_path([self._valid_row()])
        try:
            self._call("--preview", str(path), "--user", self.head.username)
        finally:
            path.unlink()
        batch = ReportImportBatch.objects.latest("pk")
        output = self._call("--commit", str(batch.pk), "--user", self.head.username)
        self.assertIn("أُنشئ 1", output)
        self.assertTrue(Finding.objects.filter(engagement=self.engagement, finding_number="1").exists())

    def test_reject_via_command(self):
        path = _csv_path([self._valid_row()])
        try:
            self._call("--preview", str(path), "--user", self.head.username)
        finally:
            path.unlink()
        batch = ReportImportBatch.objects.latest("pk")
        output = self._call("--reject", str(batch.pk), "--user", self.head.username)
        self.assertIn("رُفِضت الدفعة", output)
        batch.refresh_from_db()
        self.assertEqual(batch.state, ImportState.REJECTED)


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


class ImporterSafetyTests(ReportImportBase):
    def test_empty_csv_rejected(self):
        path = Path(tempfile.mkdtemp()) / "empty.csv"
        path.write_bytes(b"")
        try:
            with self.assertRaises(ValidationError):
                importer.parse_file(path.open("rb"))
        finally:
            path.unlink()

    def test_csv_with_only_newlines_rejected(self):
        path = Path(tempfile.mkdtemp()) / "blank.csv"
        path.write_bytes(b"\n\n\n")
        try:
            with self.assertRaises(ValidationError):
                importer.parse_file(path.open("rb"))
        finally:
            path.unlink()

    def test_corrupt_xlsx_rejected(self):
        from io import BytesIO

        with self.assertRaises(ValidationError):
            importer.parse_file(BytesIO(b"PK\x03\x04 this is not a real xlsx file"))

    def test_oversized_file_rejected(self):
        from io import BytesIO

        oversized = b"engagement_number," + b"x" * (importer.IMPORT_MAX_FILE_SIZE + 1)
        with self.assertRaises(ValidationError):
            importer.parse_file(BytesIO(oversized))

    def test_row_limit_enforced(self):
        path = _csv_path([self._valid_row()] * (importer.IMPORT_MAX_ROWS + 1))
        try:
            with self.assertRaises(ValidationError):
                importer.parse_file(path.open("rb"))
        finally:
            path.unlink()


class ImportCommitAuditTests(ReportImportBase):
    def test_commit_records_per_finding_events(self):
        from apps.auditlog.models import AuditEvent

        path = _csv_path([self._valid_row()])
        try:
            batch, parsed = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        created, updated = importer.commit_batch(batch, self.head)
        self.assertEqual((created, updated), (1, 0))
        finding = Finding.objects.get(engagement=self.engagement, finding_number="1")
        event = AuditEvent.objects.filter(
            event_code="report_import_finding_created",
            object_id=str(finding.pk),
        ).first()
        self.assertIsNotNone(event)
        self.assertEqual(event.detail.get("batch_id"), str(batch.pk))
        self.assertEqual(event.detail.get("engagement_number"), self.engagement.engagement_number)

    def test_commit_update_records_old_and_new_values(self):
        from apps.auditlog.models import AuditEvent

        importer.preview_file_row = None
        path = _csv_path([self._valid_row()])
        try:
            batch, _ = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        importer.commit_batch(batch, self.head)

        modified = self._row_by_dict(self._valid_row(), statement="الواقع المحدَّث")
        path = _csv_path([modified])
        try:
            batch, _ = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        created, updated = importer.commit_batch(batch, self.head)
        self.assertEqual((created, updated), (0, 1))
        finding = Finding.objects.get(engagement=self.engagement, finding_number="1")
        event = AuditEvent.objects.filter(
            event_code="report_import_finding_updated",
            object_id=str(finding.pk),
        ).first()
        self.assertIsNotNone(event)
        self.assertEqual(event.detail["new"]["statement"], "الواقع المحدَّث")
        self.assertEqual(event.detail["old"]["statement"], "الواقع")

    def test_double_commit_blocked(self):
        path = _csv_path([self._valid_row()])
        try:
            batch, _ = importer.preview_batch(path.open("rb"), self.head)
        finally:
            path.unlink()
        importer.commit_batch(batch, self.head)
        with self.assertRaises(ValidationError):
            importer.commit_batch(batch, self.head)
