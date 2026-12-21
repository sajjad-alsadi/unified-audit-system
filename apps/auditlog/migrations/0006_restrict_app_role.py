import os
import re

from django.db import migrations

_ROLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def restrict_app_role(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    app_user = os.environ.get("POSTGRES_APP_USER", "")
    if not app_user or not _ROLE_NAME_RE.match(app_user):
        return
    if app_user == schema_editor.connection.settings_dict["USER"]:
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [app_user])
        if cursor.fetchone() is None:
            return
        cursor.execute("SELECT to_regclass('public.auditlog_auditevent')")
        if cursor.fetchone()[0] is None:
            return
        quoted_user = schema_editor.connection.ops.quote_name(app_user)
        cursor.execute(f"REVOKE UPDATE, DELETE ON TABLE public.auditlog_auditevent FROM {quoted_user}")


def unrestricted(apps, schema_editor):
    migrations.RunPython.noop(apps, schema_editor)


class Migration(migrations.Migration):

    dependencies = [("auditlog", "0005_auditevent_hash_version")]

    operations = [
        migrations.RunPython(restrict_app_role, unrestricted),
    ]
