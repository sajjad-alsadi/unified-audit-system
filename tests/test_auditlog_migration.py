import importlib
import os
from unittest import mock

from django.test import SimpleTestCase

migration = importlib.import_module("apps.auditlog.migrations.0007_enforce_app_role_restrictions")


class MigrationGraphTests(SimpleTestCase):
    def test_enforcement_is_a_new_migration_after_published_0006(self):
        self.assertEqual(migration.Migration.dependencies, [("auditlog", "0006_restrict_app_role")])


def schema_editor(vendor="postgresql", user="audit_admin", rows=()):
    connection = mock.MagicMock()
    connection.vendor = vendor
    connection.settings_dict = {"USER": user}
    connection.ops.quote_name.side_effect = lambda value: f'"{value}"'
    cursor = mock.MagicMock()
    cursor.fetchone.side_effect = list(rows)
    connection.cursor.return_value.__enter__.return_value = cursor
    editor = mock.MagicMock()
    editor.connection = connection
    return editor, cursor


@mock.patch.dict(os.environ, {"DEBUG": "0"})
class RestrictAppRoleProductionTests(SimpleTestCase):
    def test_non_postgresql_fails_closed_in_production(self):
        editor, _ = schema_editor(vendor="sqlite3")
        with self.assertRaises(RuntimeError):
            migration.enforce_app_role_restrictions(None, editor)

    def test_missing_app_user_fails_closed(self):
        editor, _ = schema_editor()
        with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": ""}):
            with self.assertRaises(RuntimeError):
                migration.enforce_app_role_restrictions(None, editor)

    def test_invalid_app_user_fails_closed(self):
        editor, _ = schema_editor()
        with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": "bad-role;DROP TABLE x"}):
            with self.assertRaises(RuntimeError):
                migration.enforce_app_role_restrictions(None, editor)

    def test_runtime_admin_user_fails_closed(self):
        editor, _ = schema_editor(user="audit_admin")
        with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": "audit_admin"}):
            with self.assertRaises(RuntimeError):
                migration.enforce_app_role_restrictions(None, editor)

    def test_missing_role_fails_closed(self):
        editor, _ = schema_editor(rows=[None])
        with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": "audit_app"}):
            with self.assertRaises(RuntimeError):
                migration.enforce_app_role_restrictions(None, editor)

    def test_missing_audit_table_fails_closed(self):
        editor, _ = schema_editor(rows=[(1,), (None,)])
        with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": "audit_app"}):
            with self.assertRaises(RuntimeError):
                migration.enforce_app_role_restrictions(None, editor)

    def test_remaining_write_privilege_fails_closed(self):
        editor, _ = schema_editor(rows=[(1,), ("public.auditlog_auditevent",), (True, False, False, False)])
        with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": "audit_app"}):
            with self.assertRaises(RuntimeError):
                migration.enforce_app_role_restrictions(None, editor)

    def test_success_revokes_and_verifies_all_write_privileges(self):
        editor, cursor = schema_editor(
            rows=[(1,), ("public.auditlog_auditevent",), (False, False, False, False)]
        )
        with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": "audit_app"}):
            migration.enforce_app_role_restrictions(None, editor)
        statements = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertTrue(any("REVOKE UPDATE, DELETE, TRUNCATE, TRIGGER" in sql for sql in statements))
        self.assertTrue(any("has_table_privilege" in sql for sql in statements))


@mock.patch.dict(os.environ, {"DEBUG": "1"})
class RestrictAppRoleDevelopmentTests(SimpleTestCase):
    def test_non_postgresql_is_allowed_only_in_development(self):
        editor, _ = schema_editor(vendor="sqlite3")
        with mock.patch.dict(os.environ, {"POSTGRES_APP_USER": ""}):
            migration.enforce_app_role_restrictions(None, editor)
