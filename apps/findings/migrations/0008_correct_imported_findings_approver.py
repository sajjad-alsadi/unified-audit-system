from django.db import migrations


def correct_imported_approvers(apps, schema_editor):
    from apps.findings.import_attribution import correct_legacy_imported_approvals

    correct_legacy_imported_approvals()


def noop(apps, schema_editor):
    return None


class Migration(migrations.Migration):

    dependencies = [
        ("findings", "0007_remove_finding_chk_finding_approved_requires_approver_and_more"),
    ]

    operations = [
        migrations.RunPython(correct_imported_approvers, noop),
    ]
