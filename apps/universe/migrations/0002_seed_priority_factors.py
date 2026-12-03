from django.db import migrations

FACTORS = [
    ("fraud_indicators", "مؤشرات الاحتيال", "Fraud indicators"),
    ("operational_technical", "المخاطر التشغيلية أو التقنية", "Operational or technical risks"),
    ("past_results", "نتائج التفتيش وأعمال التدقيق السابقة", "Past inspection and audit results"),
    ("regulatory_changes", "التغيرات التنظيمية أو التشريعية", "Regulatory or legislative changes"),
    ("risk_level", "مستوى الخطر المرتبط بالنشاط أو الوحدة", "Risk level of the activity or unit"),
    ("size_nature", "حجم النشاط وطبيعته", "Size and nature of the activity"),
    ("customer_complaints", "شكاوى العملاء", "Customer complaints"),
]


def seed_priority_factors(apps, schema_editor):
    PriorityFactor = apps.get_model("universe", "PriorityFactor")
    for code, name_ar, name_en in FACTORS:
        PriorityFactor.objects.get_or_create(
            code=code,
            defaults={"name_ar": name_ar, "name_en": name_en},
        )


def remove_priority_factors(apps, schema_editor):
    PriorityFactor = apps.get_model("universe", "PriorityFactor")
    PriorityFactor.objects.filter(code__in=[item[0] for item in FACTORS]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("universe", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_priority_factors, remove_priority_factors),
    ]
