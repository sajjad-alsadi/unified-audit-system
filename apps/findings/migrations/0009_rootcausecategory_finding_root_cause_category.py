from django.db import migrations, models
import django.db.models.deletion

# (code, name_ar, name_en, is_active) — M7-01 (قرار D-12: «غير مصنف» للسجلات التاريخية فقط)
ROOT_CAUSE_CATEGORIES = [
    ("individuals", "أفراد", "People", True),
    ("procedures", "إجراءات", "Processes", True),
    ("systems", "أنظمة", "Systems", True),
    ("governance", "حوكمة", "Governance", True),
    ("unclassified", "غير مصنف", "Unclassified", False),
]


def seed_categories(apps, schema_editor):
    RootCauseCategory = apps.get_model("findings", "RootCauseCategory")
    for code, name_ar, name_en, is_active in ROOT_CAUSE_CATEGORIES:
        RootCauseCategory.objects.update_or_create(
            code=code,
            defaults={"name_ar": name_ar, "name_en": name_en, "is_active": is_active},
        )
    Finding = apps.get_model("findings", "Finding")
    unclassified = RootCauseCategory.objects.get(code="unclassified")
    Finding.objects.filter(root_cause_category__isnull=True).update(
        root_cause_category=unclassified
    )


def remove_categories(apps, schema_editor):
    RootCauseCategory = apps.get_model("findings", "RootCauseCategory")
    Finding = apps.get_model("findings", "Finding")
    # ن-26: الربط PROTECT يمنع حذف التصنيفات؛ يُفك أولاً (الحقل صار يقبل الفراغ بعكس AlterField قبل هذه الخطوة).
    Finding.objects.filter(root_cause_category__isnull=False).update(root_cause_category=None)
    RootCauseCategory.objects.filter(
        code__in=[row[0] for row in ROOT_CAUSE_CATEGORIES]
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("findings", "0008_correct_imported_findings_approver"),
    ]

    operations = [
        migrations.CreateModel(
            name="RootCauseCategory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=64, unique=True)),
                ("name_ar", models.CharField(max_length=128)),
                ("name_en", models.CharField(max_length=128)),
                ("is_active", models.BooleanField(default=True)),
            ],
            options={
                "verbose_name": "تصنيف السبب الجذري",
                "verbose_name_plural": "تصنيفات الأسباب الجذرية",
                "ordering": ["id"],
            },
        ),
        migrations.AddField(
            model_name="finding",
            name="root_cause_category",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="findings", to="findings.rootcausecategory"),
        ),
        migrations.RunPython(seed_categories, remove_categories),
        migrations.AlterField(
            model_name="finding",
            name="root_cause_category",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="findings", to="findings.rootcausecategory"),
        ),
    ]
