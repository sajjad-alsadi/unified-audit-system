from django.db import migrations


def correct_imported_approvers(apps, schema_editor):
    from apps.findings.import_attribution import correct_legacy_imported_approvals

    # ن-26: النموذجان التاريخيان لا الحيّان، فلا يفشل الترحيل عند الترقية بعد إضافة حقول لاحقة.
    correct_legacy_imported_approvals(
        finding_model=apps.get_model("findings", "Finding"),
        event_model=apps.get_model("auditlog", "AuditEvent"),
    )


def noop(apps, schema_editor):
    return None


class Migration(migrations.Migration):

    dependencies = [
        ("findings", "0007_remove_finding_chk_finding_approved_requires_approver_and_more"),
        # يكتب حدث التصحيح بخدمة السجل الحية فيلزمه جدول السجل بكامل أعمدته.
        ("auditlog", "0005_auditevent_hash_version"),
    ]

    operations = [
        migrations.RunPython(correct_imported_approvers, noop),
    ]
