import os
import re

from django.db import migrations

_ROLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _production_mode():
    return os.environ.get("DEBUG", "0").strip().lower() not in ("1", "true", "yes")


def enforce_app_role_restrictions(apps, schema_editor):
    connection = schema_editor.connection
    production = _production_mode()
    if connection.vendor != "postgresql":
        if production:
            raise RuntimeError("auditlog role restriction requires PostgreSQL in production")
        return
    app_user = os.environ.get("POSTGRES_APP_USER", "")
    if not app_user or not _ROLE_NAME_RE.fullmatch(app_user):
        if production:
            raise RuntimeError("POSTGRES_APP_USER must be a valid role name in production")
        return
    if app_user == connection.settings_dict.get("USER"):
        if production:
            raise RuntimeError("the runtime database user must differ from the migration administrator")
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [app_user])
        if cursor.fetchone() is None:
            if production:
                raise RuntimeError("POSTGRES_APP_USER role does not exist")
            return
        cursor.execute("SELECT to_regclass('public.auditlog_auditevent')")
        table = cursor.fetchone()
        if table is None or table[0] is None:
            if production:
                raise RuntimeError("auditlog_auditevent table does not exist")
            return
        quoted_user = connection.ops.quote_name(app_user)
        cursor.execute(
            f"REVOKE UPDATE, DELETE, TRUNCATE, TRIGGER ON TABLE public.auditlog_auditevent FROM {quoted_user}"
        )
        cursor.execute(
            """
            SELECT has_table_privilege(%s, 'public.auditlog_auditevent', 'UPDATE'),
                   has_table_privilege(%s, 'public.auditlog_auditevent', 'DELETE'),
                   has_table_privilege(%s, 'public.auditlog_auditevent', 'TRUNCATE'),
                   has_table_privilege(%s, 'public.auditlog_auditevent', 'TRIGGER')
            """,
            [app_user, app_user, app_user, app_user],
        )
        privileges = cursor.fetchone()
        if privileges is None or any(privileges):
            raise RuntimeError("auditlog table still grants write or trigger privileges to the app role")


def unrestricted(apps, schema_editor):
    migrations.RunPython.noop(apps, schema_editor)


class Migration(migrations.Migration):

    dependencies = [("auditlog", "0006_restrict_app_role")]

    operations = [
        migrations.RunPython(enforce_app_role_restrictions, unrestricted),
    ]
