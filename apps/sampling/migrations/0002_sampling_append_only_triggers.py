"""ن-45: ثبات سجلات العينة في قاعدة البيانات لا في ORM وحده — مشغّل يمنع UPDATE/DELETE (PostgreSQL).

على نمط auditlog.0002 وretention.0004: المشغّل لـ PostgreSQL (قاعدة الإنتاج)؛ SQLite للتطوير والاختبار
يعتمد على حراسة النموذج وQuerySet الإلحاقي.
"""

from django.db import migrations

TABLES = ("sampling_samplingrun", "sampling_samplingitem")


def create_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        """
        CREATE OR REPLACE FUNCTION sampling_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'sampling records are append-only: %% blocked on %%', TG_OP, TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    for table in TABLES:
        schema_editor.execute(
            f"""
            CREATE TRIGGER {table}_append_only
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION sampling_append_only();
            """
        )


def drop_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for table in TABLES:
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table};")
    schema_editor.execute("DROP FUNCTION IF EXISTS sampling_append_only();")


class Migration(migrations.Migration):

    dependencies = [("sampling", "0001_initial")]

    operations = [
        migrations.RunPython(create_triggers, drop_triggers),
    ]
