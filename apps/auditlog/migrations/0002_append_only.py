from django.db import migrations


def create_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        """
        CREATE OR REPLACE FUNCTION auditlog_audit_event_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only: %% blocked', TG_OP;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    schema_editor.execute(
        """
        CREATE TRIGGER audit_event_append_only
        BEFORE UPDATE OR DELETE ON auditlog_auditevent
        FOR EACH ROW EXECUTE FUNCTION auditlog_audit_event_append_only();
        """
    )


def drop_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("DROP TRIGGER IF EXISTS audit_event_append_only ON auditlog_auditevent;")
    schema_editor.execute("DROP FUNCTION IF EXISTS auditlog_audit_event_append_only();")


class Migration(migrations.Migration):

    dependencies = [("auditlog", "0001_initial")]

    operations = [
        migrations.RunPython(create_trigger, drop_trigger),
    ]
