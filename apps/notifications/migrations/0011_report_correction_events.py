"""تنبيها تصحيح التقرير: قُدّم، وقُرّر فيه (docs/specs/reporting.md §2.8).

تعتمد على reports/0015، فتُعكس قبلها ومعها فحص بياناتها: آخر عملية هي أول ما يُنفَّذ عند التراجع.
"""
from importlib import import_module

from django.db import migrations, models

corrections = import_module("apps.reports.migrations.0015_report_corrections")

ADDED = ("report_correction_submitted", "report_correction_decided")


def refuse_if_used(apps, schema_editor):
    corrections.refuse_if_used(apps, schema_editor)
    if apps.get_model("notifications", "Notification").objects.filter(event_code__in=ADDED).exists():
        raise RuntimeError(
            "لا يُتراجع عن notifications/0011 ولا reports/0015: في النظام تنبيهات تصحيح تقارير، والإصدار السابق لا يعرف أنواعها. "
            "استعد القاعدة وملفاتها معاً من نسخة احتياطية."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0010_correspondence_deadline_events"),
        ("reports", "0015_report_corrections"),
    ]

    operations = [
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
                    ("report_submitted", "تقرير قُدِّم للمراجعة"),
                    ("report_returned", "إرجاع تقرير إلى المسودة"),
                    ("report_approved", "اعتماد تقرير"),
                    ("report_issued", "إصدار أو تصحيح تقرير"),
                    ("report_distributed", "توزيع تقرير"),
                    ("report_correction_submitted", "تصحيح تقرير ينتظر اعتمادك"),
                    ("report_correction_decided", "اعتماد تصحيح قدّمته لتقرير أو رفضه"),
                    ("plan_approved", "اعتماد الخطة السنوية"),
                    ("plan_changed", "تعديل الملحق التشغيلي للخطة"),
                    ("mfa_reset", "أُعيد ضبط المصادقة الثنائية لحسابك"),
                    ("account_unlocked", "فُتح قفل حسابك"),
                    ("access_request", "طلب وصول أو قرار بشأنه"),
                    ("workpaper_submitted", "ورقة عمل قُدِّمت للمراجعة"),
                    ("workpaper_returned", "قرار مراجعة ورقة عمل"),
                    ("finding_decision", "قرار اعتماد ملاحظة أو إرجاعها"),
                    ("response_decision", "قرار مراجعة رد الإدارة"),
                    ("destruction_step", "خطوة في طلب إتلاف"),
                    ("correspondence_pending", "كتاب صادر ينتظر مراجعتك أو اعتمادك"),
                    ("correspondence_decided", "اعتماد كتاب صادر أو إعادته إلى مسودة"),
                    ("correspondence_referred", "أُحيل إليك وارد"),
                    ("correspondence_due", "بقي يوم على مهلة وارد محال إليك"),
                    ("correspondence_overdue", "تجاوز مهلة وارد محال"),
                ],
                max_length=32,
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, refuse_if_used),
    ]
