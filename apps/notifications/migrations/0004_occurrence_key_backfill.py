# مفتاح الحدوث (S4-4.1): إضافة الحقل وتعبئته للصفوف القائمة. التغيير على القيد في 0005 (هجرة منفصلة: لا DDL بعد DML في معاملة واحدة).

from django.db import migrations, models


def backfill(apps, schema_editor):
    """المؤرَّخة: المفتاح هو التاريخ (يطابق سلوك القيد القديم). غير المؤرَّخة: أقدمها يحتفظ بـ"" والمكرَّر يأخذ legacy:<id> فلا يضيع صف."""
    Notification = apps.get_model("notifications", "Notification")
    for row in Notification.objects.filter(due_date__isnull=False).only("pk", "due_date").iterator():
        Notification.objects.filter(pk=row.pk).update(occurrence_key=row.due_date.isoformat())
    seen = set()
    undated = Notification.objects.filter(due_date__isnull=True).order_by("created_at", "pk")
    for row in undated.only("pk", "event_code", "recipient_id", "target_type", "target_id").iterator():
        group = (row.event_code, row.recipient_id, row.target_type, row.target_id)
        if group in seen:
            Notification.objects.filter(pk=row.pk).update(occurrence_key=f"legacy:{row.pk}")
        else:
            seen.add(group)


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0003_storagecapacitystate_alter_notification_event_code"),
    ]

    operations = [
        migrations.AddField(
            model_name="notification",
            name="occurrence_key",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
