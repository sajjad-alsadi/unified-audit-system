from django.db import migrations

# (code, amount_threshold, business_start, business_end, weekend_days, timezone_name)
# القواعد الافتراضية الأربع تُشحن مسوداتٍ معطّلة (D-17) — يفعّلها الاعتماد فقط (D-16).
DEFAULT_TXN_RULES = [
    ("duplicate_reference", None, None, None, "4,5", "Asia/Baghdad"),
    ("amount_threshold", None, None, None, "4,5", "Asia/Baghdad"),
    ("outside_hours", None, "08:00", "17:00", "4,5", "Asia/Baghdad"),
    ("sequence_gap", None, None, None, "4,5", "Asia/Baghdad"),
]


def seed_default_rules(apps, schema_editor):
    TxnRule = apps.get_model("txn_analysis", "TxnRule")
    for code, amount_threshold, business_start, business_end, weekend_days, timezone_name in DEFAULT_TXN_RULES:
        if not TxnRule.objects.filter(code=code).exists():
            TxnRule.objects.create(
                code=code,
                version_no=1,
                amount_threshold=amount_threshold,
                business_start=business_start,
                business_end=business_end,
                weekend_days=weekend_days,
                timezone_name=timezone_name,
                is_enabled=False,
                created_by=None,
            )


def remove_default_rules(apps, schema_editor):
    TxnRule = apps.get_model("txn_analysis", "TxnRule")
    TxnRule.objects.filter(
        code__in=[row[0] for row in DEFAULT_TXN_RULES],
        created_by=None,
        approved_by=None,
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("txn_analysis", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_default_rules, remove_default_rules),
    ]
