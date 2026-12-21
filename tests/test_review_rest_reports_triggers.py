"""ن-13: حماية نسخ التقارير والتوزيعات واللقطة المعتمدة على مستوى قاعدة البيانات (مشغّلات PostgreSQL).

المشغّلات تُنشأ على PostgreSQL فقط (مثل auditlog/0002)؛ على SQLite الترحيل لا يفعل شيئاً، ويتحقق الاختبار من ذلك
ومن أن نص SQL يغطي الجداول والعمليات المطلوبة.
"""
import importlib

from django.db import connection
from django.test import SimpleTestCase, TestCase

migration = importlib.import_module("apps.reports.migrations.0007_report_immutability_triggers")


class _RecordingEditor:
    def __init__(self, vendor):
        self.connection = type("Conn", (), {"vendor": vendor})()
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append(sql)


class TriggerMigrationTests(SimpleTestCase):
    def test_migration_is_a_no_op_off_postgresql(self):
        editor = _RecordingEditor("sqlite")
        migration.create_triggers(None, editor)
        migration.drop_triggers(None, editor)
        self.assertEqual(editor.statements, [])

    def test_migration_creates_triggers_on_postgresql(self):
        editor = _RecordingEditor("postgresql")
        migration.create_triggers(None, editor)
        sql = "\n".join(editor.statements)
        for table in ("reports_reportversion", "reports_reportdistribution", "reports_periodicreport"):
            self.assertIn(f"ON {table}", sql)
        self.assertIn("BEFORE UPDATE OR DELETE ON reports_reportversion", sql)
        self.assertIn("BEFORE UPDATE OR DELETE ON reports_reportdistribution", sql)
        self.assertIn("BEFORE UPDATE ON reports_periodicreport", sql)
        self.assertIn("approved_content", sql)
        editor = _RecordingEditor("postgresql")
        migration.drop_triggers(None, editor)
        self.assertTrue(all("DROP" in statement for statement in editor.statements))
        self.assertEqual(len(editor.statements), 6)


class TriggerAppliedTests(TestCase):
    def test_sqlite_test_database_has_no_report_triggers(self):
        if connection.vendor != "sqlite":
            self.skipTest("SQLite only")
        with connection.cursor() as cursor:
            cursor.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name LIKE 'reports_%'")
            self.assertEqual(cursor.fetchall(), [])
