"""حقول الكتاب المحرَّر وقيوده، وتجميدها بالترقيم في القاعدة نفسها (docs/specs/correspondence.md §5 و§7 و§14).

الصفوف القائمة تأخذ نصاً وغرضاً فارغين وعلاقات NULL، فلا يمس الترحيل قيداً مرقّماً.
وللتراجع: يُفحص المانع أولاً (آخر عملية أول ما يُنفَّذ)، ثم تعود دالة 0003 قبل إسقاط الأعمدة التي تقرؤها دالة هذه الهجرة.
"""
from importlib import import_module

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models

base = import_module("apps.correspondence.migrations.0003_register_protection")

FROZEN = (*base.FROZEN, "body", "template_version_id", "purpose", "refers_to_id")

ENTRY_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION correspondence_entry_numbered() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.number IS NOT NULL THEN
            RAISE EXCEPTION 'correspondence_entry numbered entry: DELETE blocked';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.number IS NULL THEN
        RETURN NEW;
    END IF;
    IF {base._changed(FROZEN)}
       OR ((OLD.kind IN ('report', 'start') OR OLD.purpose <> '')
           AND NEW.engagement_id IS DISTINCT FROM OLD.engagement_id)
       OR (OLD.direction = 'outgoing' AND (
            {base._changed(base.FROZEN_OUTGOING)}))
       OR (OLD.direction = 'incoming' AND (
            {base._changed(base.FROZEN_INCOMING)})) THEN
        RAISE EXCEPTION 'correspondence_entry numbered entry is immutable';
    END IF;
    IF NEW.status <> OLD.status AND (OLD.status, NEW.status) NOT IN ({base._MOVES}) THEN
        RAISE EXCEPTION 'correspondence_entry numbered entry: status change blocked';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
"""


def freeze_new_fields(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(ENTRY_FUNCTION_SQL)


def restore_previous_function(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(base.ENTRY_FUNCTION_SQL)


def refuse_if_used(apps, schema_editor):
    if apps.get_model("correspondence", "Entry").objects.filter(kind__in=["start", "general"]).exists():
        raise RuntimeError(
            "لا يُتراجع عن correspondence/0005: في السجل كتب محرَّرة، والتراجع يمحو نصوصها. استعد القاعدة وملفاتها معاً من نسخة احتياطية."
        )


class Migration(migrations.Migration):

    dependencies = [("correspondence", "0004_letter_templates")]

    operations = [
        migrations.AddField(
            model_name="entry",
            name="body",
            field=models.TextField(
                blank=True,
                validators=[django.core.validators.MaxLengthValidator(10000)],
            ),
        ),
        migrations.AddField(
            model_name="entry",
            name="purpose",
            field=models.CharField(
                blank=True, choices=[("cancellation", "إلغاء مهمة")], max_length=16
            ),
        ),
        migrations.AddField(
            model_name="entry",
            name="refers_to",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="referring_entries",
                to="correspondence.entry",
            ),
        ),
        migrations.AddField(
            model_name="entry",
            name="template_version",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="correspondence.templateversion",
            ),
        ),
        migrations.AlterField(
            model_name="entry",
            name="kind",
            field=models.CharField(
                choices=[
                    ("ready", "صادر جاهز"),
                    ("start", "كتاب بدء مهمة"),
                    ("general", "كتاب عام"),
                    ("report", "تقرير"),
                    ("incoming", "وارد"),
                ],
                max_length=16,
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("kind", "start"), _negated=True),
                    ("engagement__isnull", False),
                    _connector="OR",
                ),
                name="chk_correspondence_start_engagement",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("purpose", ""),
                    models.Q(
                        ("engagement__isnull", False),
                        ("kind", "general"),
                        ("refers_to__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="chk_correspondence_purpose",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("kind__in", ["start", "general"]), _negated=True),
                    ("number__isnull", True),
                    models.Q(("body", ""), _negated=True),
                    _connector="OR",
                ),
                name="chk_correspondence_composed_body",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("is_deleted", False),
                    ("kind", "start"),
                    models.Q(("status", "cancelled"), _negated=True),
                ),
                fields=("engagement",),
                name="uniq_correspondence_active_start",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("is_deleted", False),
                    ("purpose", "cancellation"),
                    models.Q(("status", "cancelled"), _negated=True),
                ),
                fields=("engagement",),
                name="uniq_correspondence_active_cancellation",
            ),
        ),
        migrations.RunPython(freeze_new_fields, restore_previous_function),
        migrations.RunPython(migrations.RunPython.noop, refuse_if_used),
    ]
