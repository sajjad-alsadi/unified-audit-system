# قيد التفرّد على مفتاح الحدوث بدل due_date (S4-4.1) + أنواع أحداث الإجراءات.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0004_occurrence_key_backfill"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="notification",
            name="uniq_notification_event_recipient_target",
        ),
        migrations.AlterField(
            model_name="notification",
            name="event_code",
            field=models.CharField(
                choices=[
                    ("response_started", "بدء مهلة الرد"),
                    ("response_deadline_reminder", "تذكير قبل انتهاء مهلة الرد"),
                    ("response_overdue", "تأخر الرد"),
                    ("closure_overdue", "تجاوز مُدى الإغلاق"),
                    ("critical_finding_alert", "ملاحظة حرجة أو تجاوز حد التحمّل"),
                    ("task_overdue", "مهمة متأخرة"),
                    ("audit_due_approaching", "اقتراب موعد التدقيق"),
                    ("security_alert", "تنبيه أمني"),
                    ("storage_capacity_warning", "تجاوز عتبة السعة 70%"),
                    ("storage_capacity_critical", "تجاوز عتبة السعة 85%"),
                    ("storage_capacity_check_failed", "فشل فحص السعة"),
                    ("task_assigned", "إسناد مهمة"),
                    ("task_status_changed", "تغيّر حالة مهمة"),
                    ("engagement_member", "إسناد أو سحب عضو من مهمة التدقيق"),
                ],
                max_length=32,
            ),
        ),
        migrations.AddConstraint(
            model_name="notification",
            constraint=models.UniqueConstraint(
                fields=("event_code", "recipient", "target_type", "target_id", "occurrence_key"),
                name="uniq_notification_occurrence",
            ),
        ),
    ]
