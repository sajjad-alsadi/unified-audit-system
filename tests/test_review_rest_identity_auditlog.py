"""تصدير سجل التدقيق: لا حقن صيغ (م-01)، والتصدير نفسه يُسجَّل ذرّياً (م-02)."""
import io
from unittest.mock import patch

import openpyxl

from apps.auditlog.models import AuditEvent

from tests.test_auditlog_views import AuditLogSetup
from tests.test_periodic_review import _login

FORMULA = '=HYPERLINK("http://example.invalid/x","click")'


class AuditLogExportFormulaInjectionTests(AuditLogSetup):
    def test_attacker_controlled_username_is_exported_as_text_not_formula(self):
        self.make_event(event_code="login_failed", username_snapshot=FORMULA, object_type="", object_id="", detail={})
        _login(self.client, "chief")
        response = self.client.get("/audit-log/export/?event_code=login_failed")
        self.assertEqual(response.status_code, 200)
        sheet = openpyxl.load_workbook(io.BytesIO(b"".join(response.streaming_content))).active
        cells = [row[2] for row in sheet.iter_rows(min_row=2) if row[2].value == FORMULA]
        self.assertTrue(cells, "اسم المستخدم المصدَّر مفقود")
        for cell in cells:
            self.assertEqual(cell.data_type, "s")


class AuditLogExportIsAuditedTests(AuditLogSetup):
    def test_export_records_event_with_filters_and_row_count(self):
        _login(self.client, "chief")
        response = self.client.get("/audit-log/export/?event_code=login_failed&result=failed")
        self.assertEqual(response.status_code, 200)
        event = AuditEvent.objects.filter(event_code="auditlog_exported").get()
        self.assertEqual(event.username_snapshot, "chief")
        self.assertEqual(event.detail["filters"]["event_code"], "login_failed")
        self.assertEqual(event.detail["filters"]["result"], "failed")
        self.assertEqual(event.detail["row_count"], 1)

    def test_export_fails_closed_when_audit_record_fails(self):
        _login(self.client, "chief")
        with patch("apps.auditlog.views.record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                self.client.get("/audit-log/export/")
        self.assertFalse(AuditEvent.objects.filter(event_code="auditlog_exported").exists())
