from django.db import migrations


def backfill(apps, schema_editor):
    from apps.auditlog.service import backfill_audit_chain

    backfill_audit_chain()


def noop(apps, schema_editor):
    return None


class Migration(migrations.Migration):

    dependencies = [("auditlog", "0003_auditevent_entry_hash_auditevent_prev_hash_and_more")]

    operations = [
        migrations.RunPython(backfill, noop),
    ]
