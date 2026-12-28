import uuid

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.db.utils import DatabaseError
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import (
    GENESIS_HASH,
    backfill_audit_chain,
    compute_entry_hash,
    record,
)
from tests.base import BaseUserTestCase, make_user


class AuditChainTests(BaseUserTestCase):
    def _record_three(self):
        user = make_user("chainauditor")
        e1 = record("alpha", actor=user, ip="10.1.1.1", object_type="t", object_id="1", detail={"n": 1})
        e2 = record("beta", actor=user, ip="10.1.1.2", object_type="t", object_id="2")
        e3 = record("gamma", username="anon", result=AuditEvent.RESULT_FAILED, detail={"q": "x"})
        return e1, e2, e3

    def test_first_event_links_to_genesis(self):
        user = make_user("chainauditor")
        event = record("alpha", actor=user)
        self.assertEqual(event.prev_hash, GENESIS_HASH)
        self.assertEqual(event.entry_hash, compute_entry_hash(event))
        self.assertTrue(timezone.is_aware(event.created_at))

    def test_event_is_inserted_without_trying_an_update(self):
        """دور التطبيق في الإنتاج بلا UPDATE على هذا الجدول: محاولته أولاً تُفشل كل حدث (PRD D4)."""
        with CaptureQueriesContext(connection) as captured:
            record("alpha", username="anon")
        written = [query["sql"] for query in captured.captured_queries if query["sql"].startswith(("INSERT", "UPDATE"))]
        self.assertEqual([sql.split(" ")[0] for sql in written], ["INSERT"])

    def test_chain_links_each_event_to_previous(self):
        e1, e2, e3 = self._record_three()
        self.assertEqual(e2.prev_hash, e1.entry_hash)
        self.assertEqual(e3.prev_hash, e2.entry_hash)
        self.assertNotEqual(e1.entry_hash, e2.entry_hash)
        self.assertNotEqual(e2.entry_hash, e3.entry_hash)

    def test_recorded_events_pass_chain_check(self):
        self._record_three()
        out = self._run_check()
        self.assertIn("OK (3 events verified)", out)

    def test_chain_covers_event_fields(self):
        user = make_user("chainauditor")
        base = record("alpha", actor=user, ip="10.1.1.1", object_type="t", object_id="1", detail={"n": 1})
        variants = [
            {"event_code": "other"},
            {"username": "someone"},
            {"ip": "10.9.9.9"},
            {"object_type": "finding"},
            {"object_id": "42"},
            {"result": AuditEvent.RESULT_FAILED},
            {"detail": {"n": 2}},
        ]
        for variant in variants:
            kwargs = {"event_code": "alpha", "actor": user, "ip": "10.1.1.1", "object_type": "t", "object_id": "1", "detail": {"n": 1}}
            kwargs.update(variant)
            other = record(**kwargs)
            self.assertNotEqual(base.entry_hash, other.entry_hash, variant)

    def test_tampering_detected_by_check(self):
        self._record_three()
        event = AuditEvent.objects.order_by("created_at", "id").first()
        self._raw_update_detail(event, {"n": 999})
        with self.assertRaises(CommandError) as ctx:
            call_command("check_audit_chain")
        self.assertIn(str(event.id), str(ctx.exception))
        self.assertIn("entry_hash mismatch", str(ctx.exception))

    def test_backfill_is_idempotent(self):
        self._record_three()
        first = backfill_audit_chain()
        second = backfill_audit_chain()
        self.assertEqual(first, 3)
        self.assertEqual(second, 3)
        out = self._run_check()
        self.assertIn("OK (3 events verified)", out)

    def test_backfill_repairs_directly_created_events(self):
        user = make_user("chainauditor")
        AuditEvent.objects.create(id=uuid.uuid4(), event_code="raw", username_snapshot="x", detail={})
        after_raw = record("after_raw", actor=user)
        self.assertEqual(after_raw.prev_hash, GENESIS_HASH)
        self.assertEqual(after_raw.entry_hash, compute_entry_hash(after_raw))
        out = self._run_check()
        self.assertIn("chain broken", out)
        count = backfill_audit_chain()
        self.assertEqual(count, 2)
        out = self._run_check()
        self.assertIn("OK (2 events verified)", out)

    def test_append_only_trigger_blocks_update_on_postgres(self):
        if connection.vendor != "postgresql":
            self.skipTest("append-only trigger is PostgreSQL-only")
        self._record_three()
        with self.assertRaises(DatabaseError), connection.cursor() as cursor:
            cursor.execute("UPDATE auditlog_auditevent SET result = %s", ["failed"])

    def _run_check(self):
        from io import StringIO

        buffer = StringIO()
        try:
            call_command("check_audit_chain", stdout=buffer)
        except CommandError as exc:
            return str(exc)
        return buffer.getvalue()

    def _raw_update_detail(self, event, detail_json_text):
        import json

        payload = json.dumps(detail_json_text)
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("DROP TRIGGER IF EXISTS audit_event_append_only ON auditlog_auditevent")
            id_param = event.id if connection.vendor == "postgresql" else event.id.hex
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE auditlog_auditevent SET detail = %s WHERE id = %s",
                    [payload, id_param],
                )
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute(
                        "CREATE OR REPLACE FUNCTION auditlog_audit_event_append_only() RETURNS trigger AS $$ "
                        "BEGIN RAISE EXCEPTION 'audit_log is append-only: % blocked', TG_OP; END; "
                        "$$ LANGUAGE plpgsql;"
                    )
                    cursor.execute(
                        "CREATE TRIGGER audit_event_append_only "
                        "BEFORE UPDATE OR DELETE ON auditlog_auditevent "
                        "FOR EACH ROW EXECUTE FUNCTION auditlog_audit_event_append_only();"
                    )


class EntryHashUnitTests(BaseUserTestCase):
    def test_compute_entry_hash_handles_naive_created_at(self):
        from datetime import datetime, timezone as dt_timezone

        from apps.auditlog.service import compute_entry_hash
        from apps.auditlog.service import GENESIS_HASH

        event = AuditEvent(
            id=uuid.uuid4(),
            event_code="unit_test_event",
            username_snapshot="naive_user",
            object_type="tests.AuditEvent",
            object_id="",
            result=AuditEvent.RESULT_SUCCESS,
            detail={"k": "v"},
            prev_hash=GENESIS_HASH,
            created_at=datetime(2026, 12, 9, 12, 0, 0),
        )
        naive_hash = compute_entry_hash(event)
        event.created_at = datetime(2026, 12, 9, 12, 0, 0, tzinfo=dt_timezone.utc)
        self.assertEqual(compute_entry_hash(event), naive_hash)

    def test_entry_hash_changes_with_prev_hash(self):
        from apps.auditlog.service import compute_entry_hash

        event = AuditEvent(
            id=uuid.uuid4(),
            event_code="unit_test_event",
            username_snapshot="user",
            object_type="tests.AuditEvent",
            object_id="",
            result=AuditEvent.RESULT_SUCCESS,
            detail={},
            prev_hash="a" * 64,
            created_at=timezone.now(),
        )
        base_hash = compute_entry_hash(event)
        event.prev_hash = "b" * 64
        self.assertNotEqual(compute_entry_hash(event), base_hash)

    def test_v3_hash_prevents_delimiter_collision(self):
        from apps.auditlog.service import GENESIS_HASH, compute_entry_hash

        common = {
            "id": uuid.uuid4(),
            "object_type": "tests.AuditEvent",
            "object_id": "",
            "result": AuditEvent.RESULT_SUCCESS,
            "detail": {},
            "prev_hash": GENESIS_HASH,
            "created_at": timezone.now(),
            "hash_version": 3,
        }
        first = AuditEvent(**common, event_code="alpha", username_snapshot="x|bob")
        second = AuditEvent(**common, event_code="alpha|x", username_snapshot="bob")
        self.assertNotEqual(compute_entry_hash(first), compute_entry_hash(second))


class HashVersionTests(BaseUserTestCase):
    def _tamper_update(self, queryset, **fields):
        from django.db import connection
        from apps.auditlog.service import (
            APPEND_ONLY_FUNCTION_SQL,
            APPEND_ONLY_TRIGGER_SQL,
            DROP_APPEND_ONLY_TRIGGER_SQL,
        )

        suspended = connection.vendor == "postgresql"
        if suspended:
            with connection.cursor() as cursor:
                cursor.execute(DROP_APPEND_ONLY_TRIGGER_SQL)
        try:
            queryset.update(**fields)
        finally:
            if suspended:
                with connection.cursor() as cursor:
                    cursor.execute(APPEND_ONLY_FUNCTION_SQL)
                    cursor.execute(APPEND_ONLY_TRIGGER_SQL)

    def test_new_events_use_v3_with_actor_in_hash(self):
        from apps.auditlog.service import HASH_VERSION_V3

        user = make_user("v2actor")
        event = record("v2event", actor=user, object_type="t", object_id="1")
        self.assertEqual(event.hash_version, HASH_VERSION_V3)

        event.actor = make_user("v2other")
        self.assertNotEqual(compute_entry_hash(event), event.entry_hash)

    def test_actor_tampering_detected_by_chain_check(self):
        from django.core.management.base import CommandError

        user = make_user("v2actor")
        other = make_user("v2other")
        event = record("v2event", actor=user, object_type="t", object_id="1")
        self._tamper_update(AuditEvent.objects.filter(pk=event.pk), actor_id=other.pk)
        with self.assertRaises(CommandError):
            call_command("check_audit_chain")

    def test_zero_hash_version_is_rejected(self):
        event = record("zero-version", object_type="t", object_id="1")
        event.hash_version = 0
        with self.assertRaises(ValueError):
            compute_entry_hash(event)

    def test_unknown_hash_version_is_reported_as_chain_failure(self):
        event = record("unknown-version", object_type="t", object_id="1")
        self._tamper_update(AuditEvent.objects.filter(pk=event.pk), hash_version=99)
        with self.assertRaises(CommandError) as ctx:
            call_command("check_audit_chain")
        self.assertIn("unsupported audit hash version", str(ctx.exception))
        self.assertIn(str(event.id), str(ctx.exception))
        from apps.ops.models import OpsStatus
        self.assertEqual(OpsStatus.objects.get(component="audit_chain").status, OpsStatus.Status.FAILED)

    def test_v1_rows_remain_valid_without_actor(self):
        from apps.auditlog.service import backfill_audit_chain

        user = make_user("v1actor")
        event = record("v1event", actor=user, object_type="t", object_id="1")
        self._tamper_update(AuditEvent.objects.filter(pk=event.pk), hash_version=1)
        event.refresh_from_db()
        self.assertEqual(event.hash_version, 1)
        self.assertEqual(backfill_audit_chain(), 1)
        event.refresh_from_db()
        self.assertEqual(event.hash_version, 1)
        self.assertEqual(compute_entry_hash(event), event.entry_hash)
        call_command("check_audit_chain")
