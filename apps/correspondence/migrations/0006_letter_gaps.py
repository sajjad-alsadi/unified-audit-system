"""بنود النواقص المغلقة، وحمايتها في القاعدة، واستثناء المهام المكتملة قبل الميزة (docs/specs/correspondence.md §6.4 و§14).

رجوع هذه الهجرة أول خطوة في كل رجوع، فتفحص ما يمنع رجوع 0005 و0004 أيضاً قبل أي تغيير، وإلا وقف الرجوع في منتصفه.
"""
from importlib import import_module

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from apps.core.app_role import revoke_from_app_role

templates = import_module("apps.correspondence.migrations.0004_letter_templates")
letters = import_module("apps.correspondence.migrations.0005_composed_letters")

TRIGGER, TABLE = "correspondence_gapdismissal_append_only_trg", "correspondence_gapdismissal"
REVOKED = {TABLE: ("UPDATE", "DELETE", "TRUNCATE", "TRIGGER")}
REASON = "مهمة اكتملت قبل تشغيل كتب المهام"


def create_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        f"CREATE TRIGGER {TRIGGER} BEFORE UPDATE OR DELETE ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION correspondence_append_only();"
    )


def drop_trigger(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {TABLE};")


def restrict_app_role(apps, schema_editor):
    revoke_from_app_role(schema_editor.connection, REVOKED)


def except_completed(apps, schema_editor):
    """الملغاة لا تحتاج: لا كتاب بدء لها يُلغى. والجارية تدخل القائمة، وزرها ينشئ كتابها."""
    GapDismissal = apps.get_model("correspondence", "GapDismissal")
    completed = apps.get_model("engagements", "Engagement").objects.filter(status="completed")
    GapDismissal.objects.bulk_create(
        GapDismissal(engagement_id=pk, kind="start", reason=REASON) for pk in completed.values_list("pk", flat=True)
    )


def refuse_if_used(apps, schema_editor):
    letters.refuse_if_used(apps, schema_editor)
    templates.refuse_if_used(apps, schema_editor)
    if apps.get_model("correspondence", "GapDismissal").objects.exclude(by=None).exists():
        raise RuntimeError(
            "لا يُتراجع عن correspondence/0006: أغلق المستخدمون بنوداً من النواقص، والتراجع يمحو أسبابها. استعد القاعدة وملفاتها معاً من نسخة احتياطية."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("correspondence", "0005_composed_letters"),
        ("engagements", "0003_workprogramprocedure_authors"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="GapDismissal",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("start", "كتاب بدء المهمة"),
                            ("cancellation", "كتاب إلغاء المهمة"),
                        ],
                        max_length=16,
                    ),
                ),
                ("reason", models.TextField()),
                ("at", models.DateTimeField(auto_now_add=True)),
                (
                    "by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "engagement",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="engagements.engagement",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("engagement", "kind"),
                        name="uniq_correspondence_gap_dismissal",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("by__isnull", False), ("kind", "start"), _connector="OR"
                        ),
                        name="chk_correspondence_gap_dismissal_actor",
                    ),
                ],
            },
        ),
        migrations.RunPython(create_trigger, drop_trigger),
        # لا تُعاد الصلاحيات عند التراجع، كما في 0003
        migrations.RunPython(restrict_app_role, migrations.RunPython.noop),
        migrations.RunPython(except_completed, refuse_if_used),
    ]
