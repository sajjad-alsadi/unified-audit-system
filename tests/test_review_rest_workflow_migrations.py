"""ن-26: ترحيلا الملاحظات 0008 و0009 لا يعتمدان على النموذج الحي، وعكس 0009 يعمل، ونوع الكائن موحَّد."""

import importlib
from unittest.mock import MagicMock, call

from django.apps import apps as live_apps
from django.test import SimpleTestCase

from apps.auditlog.models import AuditEvent

from tests.test_import_attribution import ImportApproverMigrationBase

MIGRATION_0008 = importlib.import_module("apps.findings.migrations.0008_correct_imported_findings_approver")
MIGRATION_0009 = importlib.import_module("apps.findings.migrations.0009_rootcausecategory_finding_root_cause_category")


class RecordingApps:
    def __init__(self):
        self.requested = []

    def get_model(self, app_label, model_name):
        self.requested.append((app_label, model_name))
        return live_apps.get_model(app_label, model_name)


class Migration0008Tests(ImportApproverMigrationBase):
    def test_migration_uses_historical_models_and_unified_object_type(self):
        finding = self.create_finding()
        event = self.record_import_event(finding, "report_import_finding_created", self.importer, batch_id="77")
        self.stamp_approval(finding, self.importer, event.created_at)
        recording = RecordingApps()
        MIGRATION_0008.correct_imported_approvers(recording, None)
        self.assertIn(("findings", "Finding"), recording.requested)
        self.assertIn(("auditlog", "AuditEvent"), recording.requested)
        finding.refresh_from_db()
        self.assertTrue(finding.historically_imported)
        correction = AuditEvent.objects.get(event_code="finding_import_approver_corrected")
        self.assertEqual(correction.object_type, "Finding")


class Migration0009ReverseTests(SimpleTestCase):
    def test_reverse_unlinks_findings_before_deleting_categories(self):
        manager = MagicMock()
        models = {"RootCauseCategory": manager.category, "Finding": manager.finding}
        fake_apps = MagicMock()
        fake_apps.get_model.side_effect = lambda app_label, name: models[name]
        MIGRATION_0009.remove_categories(fake_apps, None)
        calls = manager.mock_calls
        unlink = call.finding.objects.filter(root_cause_category__isnull=False).update(root_cause_category=None)
        self.assertIn(unlink, calls)
        delete_index = next(i for i, c in enumerate(calls) if c[0].endswith("delete"))
        self.assertLess(calls.index(unlink), delete_index)
