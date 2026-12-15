from unittest import mock

from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import (
    APPEND_ONLY_FUNCTION_SQL,
    APPEND_ONLY_TRIGGER_SQL,
    DROP_APPEND_ONLY_TRIGGER_SQL,
)
from apps.notifications.models import Notification
from apps.ops.models import Component, OpsStatus

from tests.base import TEST_PASSWORD, BaseUserTestCase, make_user


class OpsStatusSetup(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.sysadmin = make_user("sysroot", "sysadmin")


class RecordOpsStatusCommandTests(OpsStatusSetup):
    def test_records_known_component_with_valid_status(self):
        call_command(
            "record_ops_status",
            "--component", "backup",
            "--status", "ok",
            "--source", "scripts/backup.sh",
            "--detail", "uas-20261215-023000",
        )
        row = OpsStatus.objects.get(component="backup")
        self.assertEqual(row.status, "ok")
        self.assertEqual(row.source, "scripts/backup.sh")
        self.assertEqual(row.detail, "uas-20261215-023000")
        self.assertIsNotNone(row.checked_at)

    def test_accepts_all_declared_components(self):
        for code, _label in Component.choices:
            call_command(
                "record_ops_status",
                "--component", code,
                "--status", "ok",
                "--source", "test",
            )
        self.assertEqual(OpsStatus.objects.count(), len(Component.choices))

    def test_accepts_unknown_status_value(self):
        call_command(
            "record_ops_status",
            "--component", "ntp",
            "--status", "unknown",
            "--source", "scripts/ntp_check.sh",
        )
        self.assertEqual(OpsStatus.objects.get(component="ntp").status, "unknown")

    def test_rejects_unknown_component(self):
        with self.assertRaises(CommandError):
            call_command(
                "record_ops_status",
                "--component", "bogus",
                "--status", "ok",
                "--source", "test",
            )
        self.assertEqual(OpsStatus.objects.count(), 0)

    def test_rejects_invalid_status(self):
        with self.assertRaises(CommandError):
            call_command(
                "record_ops_status",
                "--component", "backup",
                "--status", "whatever",
                "--source", "test",
            )
        self.assertEqual(OpsStatus.objects.count(), 0)

    def test_second_record_for_same_component_upserts_single_row(self):
        call_command("record_ops_status", "--component", "backup", "--status", "ok", "--source", "s1")
        first_checked_at = OpsStatus.objects.get(component="backup").checked_at
        call_command("record_ops_status", "--component", "backup", "--status", "failed", "--source", "s2")
        self.assertEqual(OpsStatus.objects.filter(component="backup").count(), 1)
        row = OpsStatus.objects.get(component="backup")
        self.assertEqual(row.status, "failed")
        self.assertEqual(row.source, "s2")
        self.assertGreater(row.checked_at, first_checked_at)

    def test_every_record_writes_audit_event(self):
        call_command("record_ops_status", "--component", "ntp", "--status", "ok", "--source", "scripts/ntp_check.sh")
        event = AuditEvent.objects.filter(event_code="ops_status_recorded").latest("created_at")
        self.assertEqual(event.detail["component"], "ntp")
        self.assertEqual(event.detail["status"], "ok")
        self.assertEqual(event.detail["source"], "scripts/ntp_check.sh")


class BuiltinSourceTests(OpsStatusSetup):
    def test_check_audit_chain_records_ok_when_chain_is_sound(self):
        call_command("check_audit_chain")
        row = OpsStatus.objects.get(component="audit_chain")
        self.assertEqual(row.status, "ok")
        self.assertIn("events", row.detail)

    def test_check_audit_chain_records_failed_when_chain_is_broken(self):
        from apps.auditlog.service import record

        record("notification_read", username="x")
        tampered = AuditEvent.objects.latest("created_at")
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute(DROP_APPEND_ONLY_TRIGGER_SQL)
            AuditEvent.objects.filter(pk=tampered.pk).update(prev_hash="f" * 64)
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute(APPEND_ONLY_FUNCTION_SQL)
                    cursor.execute(APPEND_ONLY_TRIGGER_SQL)
        with self.assertRaises(CommandError):
            call_command("check_audit_chain")
        row = OpsStatus.objects.get(component="audit_chain")
        self.assertEqual(row.status, "failed")
        self.assertIn("chain_broken", row.detail)

    def test_notifications_scan_records_ok_on_success(self):
        call_command("notifications_scan")
        row = OpsStatus.objects.get(component="notifications_scan")
        self.assertEqual(row.status, "ok")
        self.assertIn("created", row.detail)

    def test_notifications_scan_records_failed_when_scan_raises(self):
        with mock.patch("apps.notifications.scan.run_scan", side_effect=OSError("smtp down")):
            with self.assertRaises(OSError):
                call_command("notifications_scan")
        row = OpsStatus.objects.get(component="notifications_scan")
        self.assertEqual(row.status, "failed")
        self.assertIn("smtp down", row.detail)


class HostScriptWiringTests(OpsStatusSetup):
    def test_backup_script_records_status(self):
        content = open("scripts/backup.sh").read()
        self.assertIn("record_ops_status", content)
        self.assertIn("--component backup", content)

    def test_restore_test_script_records_status_from_production(self):
        content = open("scripts/restore_test.sh").read()
        self.assertIn("record_ops_status", content)
        self.assertIn("restore_test", content)

    def test_ntp_check_script_exists_and_records_status(self):
        content = open("scripts/ntp_check.sh").read()
        self.assertIn("chronyc tracking", content)
        self.assertIn("record_ops_status", content)
        self.assertIn("ntp", content)

    def test_deployment_docs_schedule_ntp_check(self):
        content = open("docs/deployment.md").read()
        self.assertIn("ntp_check.sh", content)


class OpsStatusModelTests(OpsStatusSetup):
    def test_str_and_defaults(self):
        call_command("record_ops_status", "--component", "backup", "--status", "ok", "--source", "s")
        row = OpsStatus.objects.get(component="backup")
        self.assertIn("backup", str(row))

    def test_checked_at_is_timezone_aware(self):
        call_command("record_ops_status", "--component", "backup", "--status", "ok", "--source", "s")
        self.assertTrue(timezone.is_aware(OpsStatus.objects.get(component="backup").checked_at))

    def test_no_notifications_are_generated_for_ops_records(self):
        call_command("record_ops_status", "--component", "backup", "--status", "failed", "--source", "s")
        self.assertEqual(Notification.objects.count(), 0)
