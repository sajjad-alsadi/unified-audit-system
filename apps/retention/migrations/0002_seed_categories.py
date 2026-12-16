from django.db import migrations

CATEGORIES = [
    # (code, name_ar, name_en, retention_years, start_event, destruction_allowed) — PRD §8.5 (D-04/D-05)
    ("audit_log", "حدث النظام (سجل التدقيق)", "System event (audit log)", None, "permanent", False),
    ("findings_responses", "الملاحظات والردود", "Findings and responses", 10, "engagement_closed", True),
    (
        "workpapers_evidence",
        "أوراق العمل والأدلة والمرفقات",
        "Workpapers, evidence and attachments",
        10,
        "engagement_closed",
        True,
    ),
    ("reports", "التقارير وإصداراتها", "Reports and their versions", 10, "report_issued", False),
    ("destruction_register", "سجل الإتلاف", "Destruction register", None, "permanent", False),
]


def seed_categories(apps, schema_editor):
    RetentionCategory = apps.get_model("retention", "RetentionCategory")
    for code, name_ar, name_en, years, start_event, allowed in CATEGORIES:
        RetentionCategory.objects.update_or_create(
            code=code,
            defaults={
                "name_ar": name_ar,
                "name_en": name_en,
                "retention_years": years,
                "start_event": start_event,
                "destruction_allowed": allowed,
            },
        )


def remove_categories(apps, schema_editor):
    RetentionCategory = apps.get_model("retention", "RetentionCategory")
    RetentionCategory.objects.filter(code__in=[row[0] for row in CATEGORIES]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("retention", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_categories, remove_categories),
    ]
