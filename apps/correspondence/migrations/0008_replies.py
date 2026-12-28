"""ربط الرد بوارده وإغلاقه به، وحمايتهما في القاعدة (docs/specs/correspondence.md §5.1 و§8.2 و§14).

الصفوف القائمة تأخذ علاقتين NULL ورداً نهائياً بلا وارد، فلا يمس الترحيل قيداً مرقّماً.
وللتراجع: يُفحص المانع أولاً (آخر عملية أول ما يُنفَّذ)، ومعه إحالات 0007 فلا يُرجع نصف المرحلة ثم يُرفض باقيها؛
ثم تعود دالتا 0007 قبل إسقاط الأعمدة التي تقرؤها دالتا هذه الهجرة.
"""
from importlib import import_module

import django.db.models.deletion
from django.db import migrations, models

base = import_module("apps.correspondence.migrations.0003_register_protection")
letters = import_module("apps.correspondence.migrations.0005_composed_letters")
referrals = import_module("apps.correspondence.migrations.0007_referrals")

FROZEN = (*letters.FROZEN, "reply_to_id", "closes_transaction")
FROZEN_OUTGOING = (*base.FROZEN_OUTGOING, "closed_by_reply_id")

# دالة 0007 كما هي بالأعمدة الجديدة وحدها
ENTRY_FUNCTION_SQL = referrals.ENTRY_FUNCTION_SQL.replace(base._changed(letters.FROZEN), base._changed(FROZEN)).replace(
    base._changed(base.FROZEN_OUTGOING), base._changed(FROZEN_OUTGOING)
)

# القفل غير لازم: اتجاه الوارد لا يتغير لأنه مرقّم، والرد الصادر مرقّم فلا يتغير وارده ولا علامته ولا حالته
RELATION_FUNCTION_SQL = referrals.RELATION_FUNCTION_SQL.replace(
    """    RETURN NEW;
END;""",
    """    IF NEW.reply_to_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.correspondence_entry WHERE id = NEW.reply_to_id AND direction = 'incoming'
    ) THEN
        RAISE EXCEPTION 'correspondence_entry: a reply answers an incoming entry only';
    END IF;
    IF NEW.closed_by_reply_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.correspondence_entry
        WHERE id = NEW.closed_by_reply_id AND reply_to_id = NEW.id AND closes_transaction AND status = 'issued'
    ) THEN
        RAISE EXCEPTION 'correspondence_entry: closed only by an issued final reply to the same entry';
    END IF;
    RETURN NEW;
END;""",
)


def protect_replies(apps, schema_editor):
    _execute(schema_editor, ENTRY_FUNCTION_SQL, RELATION_FUNCTION_SQL)


def restore_previous_functions(apps, schema_editor):
    _execute(schema_editor, referrals.ENTRY_FUNCTION_SQL, referrals.RELATION_FUNCTION_SQL)


def _execute(schema_editor, *functions):
    if schema_editor.connection.vendor == "postgresql":
        for function_sql in functions:
            schema_editor.execute(function_sql)


def refuse_if_used(apps, schema_editor):
    replies = models.Q(reply_to__isnull=False) | models.Q(closed_by_reply__isnull=False) | models.Q(closes_transaction=False)
    if (
        apps.get_model("correspondence", "Entry").objects.filter(replies).exists()
        or apps.get_model("correspondence", "Referral").objects.exists()
    ):
        raise RuntimeError(
            "لا يُتراجع عن correspondence/0008 ولا 0007: في السجل ردود على وارد أو إحالات، والتراجع يمحوها. "
            "استعد القاعدة وملفاتها معاً من نسخة احتياطية."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("correspondence", "0007_referrals"),
    ]

    operations = [
        migrations.AddField(
            model_name="entry",
            name="reply_to",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="replies", to="correspondence.entry"
            ),
        ),
        migrations.AddField(
            model_name="entry",
            name="closes_transaction",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="entry",
            name="closed_by_reply",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="correspondence.entry"
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("reply_to__isnull", True),
                    models.Q(("direction", "outgoing"), models.Q(("kind", "report"), _negated=True)),
                    _connector="OR",
                ),
                name="chk_correspondence_reply_kind",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(("closed_by_reply__isnull", True), ("direction", "incoming"), _connector="OR"),
                name="chk_correspondence_closed_by_reply",
            ),
        ),
        migrations.RunPython(protect_replies, restore_previous_functions),
        migrations.RunPython(migrations.RunPython.noop, refuse_if_used),
    ]
