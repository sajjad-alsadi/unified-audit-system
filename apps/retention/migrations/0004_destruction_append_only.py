from django.db import migrations


def create_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        """
        CREATE OR REPLACE FUNCTION retention_destruction_record_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'destruction_record is append-only: %% blocked', TG_OP;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    schema_editor.execute(
        """
        CREATE TRIGGER destruction_record_append_only
        BEFORE UPDATE OR DELETE ON retention_destructionrecord
        FOR EACH ROW EXECUTE FUNCTION retention_destruction_record_append_only();
        """
    )


def drop_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("DROP TRIGGER IF EXISTS destruction_record_append_only ON retention_destructionrecord;")
    schema_editor.execute("DROP FUNCTION IF EXISTS retention_destruction_record_append_only();")


class Migration(migrations.Migration):

    dependencies = [("retention", "0003_destructionrequest_destructionrecord_and_more")]

    operations = [
        migrations.RunPython(create_trigger, drop_trigger),
    ]
