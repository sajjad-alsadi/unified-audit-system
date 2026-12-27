"""ربط المهمة غير المجدولة بواردها المكلِّف، ومصدر المرجع المطبوع في كتبها، وحمايتهما في القاعدة
(docs/specs/correspondence.md §8.3 و§14).

الصفوف القائمة بلا تكليف ولا مصدر ولا مرجع مؤجَّل، فلا يمس الترحيل قيداً مرقّماً، ومسودات ما قبله تُقرأ كما هي.
وللتراجع: يُفحص المانع أولاً (آخر عملية أول ما يُنفَّذ) لبيانات المرحلة كلها (0007–0009)، ثم تعود دالتا 0008
قبل إسقاط الأعمدة التي تقرؤها دالتا هذه الهجرة.
"""
from importlib import import_module

import django.db.models.deletion
from django.db import migrations, models

base = import_module("apps.correspondence.migrations.0003_register_protection")
replies = import_module("apps.correspondence.migrations.0008_replies")

FROZEN = (*replies.FROZEN, "commission_source_id", "defers_commission_ref")
FROZEN_OUTGOING = replies.FROZEN_OUTGOING

# دالة 0008 كما هي بالعمودين الجديدين وحدهما
ENTRY_FUNCTION_SQL = replies.ENTRY_FUNCTION_SQL.replace(base._changed(replies.FROZEN), base._changed(FROZEN))

# القفل غير لازم: اتجاه الوارد لا يتغير لأنه مرقّم، والمهمة غير المجدولة تبقى كذلك
RELATION_FUNCTION_SQL = replies.RELATION_FUNCTION_SQL.replace(
    """    RETURN NEW;
END;""",
    """    IF NEW.is_commission AND (NEW.direction <> 'incoming' OR NOT EXISTS (
        SELECT 1 FROM public.engagements_engagement WHERE id = NEW.engagement_id AND is_unscheduled
    )) THEN
        RAISE EXCEPTION 'correspondence_entry: a commission is an incoming entry of an unscheduled engagement';
    END IF;
    IF NEW.commission_source_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.correspondence_entry WHERE id = NEW.commission_source_id AND direction = 'incoming'
    ) THEN
        RAISE EXCEPTION 'correspondence_entry: the source of a commission reference is an incoming entry';
    END IF;
    RETURN NEW;
END;""",
)


def protect_commissions(apps, schema_editor):
    replies._execute(schema_editor, ENTRY_FUNCTION_SQL, RELATION_FUNCTION_SQL)


def restore_previous_functions(apps, schema_editor):
    replies._execute(schema_editor, replies.ENTRY_FUNCTION_SQL, replies.RELATION_FUNCTION_SQL)


def refuse_if_used(apps, schema_editor):
    used = (
        models.Q(is_commission=True)
        | models.Q(commission_source__isnull=False)
        | models.Q(defers_commission_ref=True)
        | models.Q(reply_to__isnull=False)
        | models.Q(closed_by_reply__isnull=False)
        | models.Q(closes_transaction=False)
    )
    if (
        apps.get_model("correspondence", "Entry").objects.filter(used).exists()
        or apps.get_model("correspondence", "Referral").objects.exists()
    ):
        raise RuntimeError(
            "لا يُتراجع عن correspondence/0009 ولا 0008 ولا 0007: في السجل تكليفات أو مسودات كتب يتبع مرجعها مهمتها "
            "أو ردود على وارد أو إحالات، والتراجع يمحوها. استعد القاعدة وملفاتها معاً من نسخة احتياطية."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("correspondence", "0008_replies"),
        ("engagements", "0003_workprogramprocedure_authors"),
    ]

    operations = [
        migrations.AddField(
            model_name="entry",
            name="commission_source",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="correspondence.entry"),
        ),
        migrations.AddField(
            model_name="entry",
            name="defers_commission_ref",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="entry",
            name="is_commission",
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(condition=models.Q(("is_commission", False), models.Q(("direction", "incoming"), ("engagement__isnull", False)), _connector="OR"), name="chk_correspondence_commission"),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.UniqueConstraint(condition=models.Q(("is_commission", True)), fields=("engagement",), name="uniq_correspondence_commission"),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(condition=models.Q(("commission_source__isnull", True), models.Q(("kind__in", ["start", "general"]), ("number__isnull", False)), _connector="OR"), name="chk_correspondence_commission_source"),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(condition=models.Q(("defers_commission_ref", False), models.Q(("engagement__isnull", False), ("kind__in", ["start", "general"]), ("number__isnull", True)), _connector="OR"), name="chk_correspondence_deferred_reference"),
        ),
        migrations.RunPython(protect_commissions, restore_previous_functions),
        migrations.RunPython(migrations.RunPython.noop, refuse_if_used),
    ]
