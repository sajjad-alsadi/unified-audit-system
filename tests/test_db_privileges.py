import os
import unittest
import uuid

from django.db import connections

from apps.auditlog import checks as auditlog_checks


class AuditLogPrivilegesCheckNonPostgresTests(unittest.TestCase):
    def test_check_skips_non_postgresql_connection(self):
        connections.databases["uas_check_sqlite"] = {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
        try:
            errors = auditlog_checks.check_audit_log_db_privileges(databases=["uas_check_sqlite"])
        finally:
            connections.databases.pop("uas_check_sqlite", None)
        self.assertEqual(errors, [])

    def test_check_is_registered_for_deploy(self):
        from django.core.checks.registry import registry

        self.assertIn(auditlog_checks.check_audit_log_db_privileges, registry.deployment_checks)


PG_HOST = os.environ.get("UAS_TEST_POSTGRES_HOST", "")


def _pg_settings(alias_env_prefix):
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get(f"{alias_env_prefix}_DB", "uas_priv_test"),
        "USER": os.environ.get(f"{alias_env_prefix}_USER", ""),
        "PASSWORD": os.environ.get(f"{alias_env_prefix}_PASSWORD", ""),
        "HOST": os.environ.get(f"{alias_env_prefix}_HOST", PG_HOST),
        "PORT": os.environ.get(f"{alias_env_prefix}_PORT", "5432"),
        "OPTIONS": {},
        "CONN_MAX_AGE": 0,
        "TIME_ZONE": None,
        "AUTOCOMMIT": True,
        "CONN_HEALTH_CHECKS": False,
    }


@unittest.skipUnless(PG_HOST, "يتطلب PostgreSQL حقيقياً — اضبط UAS_TEST_POSTGRES_HOST وبيانات UAS_TEST_POSTGRES_*")
class PostgresAppRoleIntegrationTests(unittest.TestCase):
    """اختبار تكامل على PostgreSQL حقيقي: يثبت أن دور التطبيق المحدود
    يستطيع INSERT لكنه عاجز فعلياً عن UPDATE/DELETE على سجل التدقيق
    حتى بعد إسقاط المُحفِِّز، وأن فحص النشر يكشف الحساب الخارق."""

    @classmethod
    def setUpClass(cls):
        import psycopg

        cls.admin_conn = psycopg.connect(
            host=PG_HOST,
            port=os.environ.get("UAS_TEST_POSTGRES_PORT", "5432"),
            user=os.environ.get("UAS_TEST_POSTGRES_USER", "postgres"),
            password=os.environ.get("UAS_TEST_POSTGRES_PASSWORD", ""),
            dbname=os.environ.get("UAS_TEST_POSTGRES_DB", "postgres"),
            autocommit=True,
        )
        suffix = uuid.uuid4().hex[:8]
        cls.app_role = f"uas_priv_app_{suffix}"
        cls.app_password = "priv-test-only"
        with cls.admin_conn.cursor() as cur:
            cur.execute(
                f"CREATE ROLE \"{cls.app_role}\" LOGIN PASSWORD '{cls.app_password}' "
                "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION"
            )
            cur.execute("CREATE TABLE auditlog_auditevent (id bigserial PRIMARY KEY, event_code text NOT NULL)")
            cur.execute("INSERT INTO auditlog_auditevent (event_code) VALUES ('probe')")
            cur.execute(f"GRANT USAGE ON SCHEMA public TO \"{cls.app_role}\"")
            cur.execute(
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO \"{cls.app_role}\""
            )
            cur.execute(
                f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO \"{cls.app_role}\""
            )
            cur.execute(
                f"REVOKE UPDATE, DELETE ON TABLE public.auditlog_auditevent FROM \"{cls.app_role}\""
            )
        connections.databases["uas_priv_app"] = _pg_settings("UAS_TEST_POSTGRES_APP")
        connections.databases["uas_priv_app"]["USER"] = cls.app_role
        connections.databases["uas_priv_app"]["PASSWORD"] = cls.app_password
        connections.databases["uas_priv_admin"] = _pg_settings("UAS_TEST_POSTGRES")
        connections["uas_priv_admin"].ensure_connection()

    @classmethod
    def tearDownClass(cls):
        for alias in ("uas_priv_app", "uas_priv_admin"):
            connection = connections[alias]
            connection.close()
            connections.databases.pop(alias, None)
        with cls.admin_conn.cursor() as cur:
            cur.execute(f'DROP TABLE IF EXISTS auditlog_auditevent CASCADE')
            cur.execute(f'DROP ROLE IF EXISTS "{cls.app_role}"')
        cls.admin_conn.close()

    def test_app_role_can_insert_but_not_update_or_delete(self):
        import psycopg
        from psycopg import errors as pg_errors

        conn = psycopg.connect(
            host=PG_HOST,
            port=os.environ.get("UAS_TEST_POSTGRES_PORT", "5432"),
            user=self.app_role,
            password=self.app_password,
            dbname=os.environ.get("UAS_TEST_POSTGRES_DB", "uas_priv_test"),
        )
        try:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO auditlog_auditevent (event_code) VALUES ('app-write')")
            conn.commit()
            with self.assertRaises(pg_errors.InsufficientPrivilege):
                with conn.cursor() as cur:
                    cur.execute("UPDATE auditlog_auditevent SET event_code = 'tampered'")
                conn.rollback()
            with self.assertRaises(pg_errors.InsufficientPrivilege):
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM auditlog_auditevent")
                conn.rollback()
        finally:
            conn.close()

    def test_deploy_check_clean_for_limited_app_role(self):
        connection = connections["uas_priv_app"]
        connection.ensure_connection()
        errors = auditlog_checks._connection_errors(connection)
        self.assertEqual([e.id for e in errors if e.id and e.id.startswith("auditlog.E")], [])

    def test_deploy_check_flags_superuser_runtime_account(self):
        connection = connections["uas_priv_admin"]
        connection.ensure_connection()
        errors = auditlog_checks._connection_errors(connection)
        error_ids = {e.id for e in errors if e.id}
        self.assertIn("auditlog.E001", error_ids)
        self.assertIn("auditlog.E002", error_ids)
        self.assertIn("auditlog.E003", error_ids)

    def test_append_only_trigger_blocks_even_the_owner(self):
        from django.db import transaction

        connection = connections["uas_priv_admin"]
        with connection.cursor() as cur:
            cur.execute(
                "CREATE OR REPLACE FUNCTION auditlog_audit_event_append_only() RETURNS trigger AS $$"
                "BEGIN RAISE EXCEPTION 'audit_log is append-only: %% blocked', TG_OP; END;"
                "$$ LANGUAGE plpgsql"
            )
            cur.execute(
                "CREATE TRIGGER audit_event_append_only "
                "BEFORE UPDATE OR DELETE ON auditlog_auditevent "
                "FOR EACH ROW EXECUTE FUNCTION auditlog_audit_event_append_only()"
            )
        with self.assertRaises(Exception):
            with transaction.atomic(using="uas_priv_admin"):
                with connection.cursor() as cur:
                    cur.execute("UPDATE auditlog_auditevent SET event_code = 'tampered'")
        with transaction.atomic(using="uas_priv_admin"):
            with connection.cursor() as cur:
                cur.execute("DROP TRIGGER audit_event_append_only ON auditlog_auditevent")
                cur.execute("DROP FUNCTION auditlog_audit_event_append_only()")
