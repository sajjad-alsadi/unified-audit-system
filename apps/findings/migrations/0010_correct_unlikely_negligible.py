from django.db import migrations


def correct_severity(apps, schema_editor):
    from apps.findings.severity_correction import recalculate_unlikely_negligible

    # النموذج التاريخي لا الحيّ، فلا يفشل الترحيل عند الترقية بعد إضافة حقول لاحقة (نمط 0008).
    numbers = recalculate_unlikely_negligible(apps.get_model("findings", "Finding"))
    if numbers:
        print(f"\n  صُحّحت درجة خطر الملاحظات: {'، '.join(numbers)}")


def noop(apps, schema_editor):
    return None


class Migration(migrations.Migration):

    dependencies = [
        ("findings", "0009_rootcausecategory_finding_root_cause_category"),
        # يكتب حدث التصحيح بخدمة السجل الحية فيلزمه جدول السجل بكامل أعمدته.
        ("auditlog", "0007_enforce_app_role_restrictions"),
    ]

    operations = [
        migrations.RunPython(correct_severity, noop),
    ]
