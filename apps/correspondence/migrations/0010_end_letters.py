"""كتاب انتهاء المهمة: تقريره ومرجع بدئه اليدوي، وحمايتها في القاعدة، واستثناء ما انتهى قبل الميزة
(docs/specs/correspondence.md §5.3 و§6.2 و§6.4 و§14).

الصفوف القائمة بلا تقرير ولا مرجع يدوي، فلا يمس الترحيل قيداً مرقّماً.
وللتراجع: يُفحص المانع أولاً (آخر عملية أول ما يُنفَّذ)، ثم تُزال الاستثناءات التي أضافها الترحيل نفسه، ثم تعود دالتا 0009
قبل إسقاط الأعمدة التي تقرؤها دالتا هذه الهجرة.
"""
from importlib import import_module

import django.db.models.deletion
from django.db import migrations, models

base = import_module("apps.correspondence.migrations.0003_register_protection")
gaps = import_module("apps.correspondence.migrations.0006_letter_gaps")
replies = import_module("apps.correspondence.migrations.0008_replies")
commissions = import_module("apps.correspondence.migrations.0009_commissions")

FROZEN = (*commissions.FROZEN, "about_report_id", "manual_reference", "manual_reference_on")
FROZEN_OUTGOING = commissions.FROZEN_OUTGOING
REASON = "مهمة انتهت قبل تشغيل كتاب الانتهاء"

# دالة 0009 كما هي بالأعمدة الجديدة، ومهمة كتاب الانتهاء ثابتة كمهمة كتاب البدء
ENTRY_FUNCTION_SQL = commissions.ENTRY_FUNCTION_SQL.replace(base._changed(commissions.FROZEN), base._changed(FROZEN)).replace(
    "OLD.kind IN ('report', 'start')", "OLD.kind IN ('report', 'start', 'end')"
)

# القفل غير لازم: التقرير الصادر لا يرجع عن إصداره ولا يتغير نوعه ولا مهمته، ونوع القيد ومهمة كتاب البدء ثابتان
RELATION_FUNCTION_SQL = commissions.RELATION_FUNCTION_SQL.replace(
    """    RETURN NEW;
END;""",
    """    IF NEW.kind = 'end' AND NOT EXISTS (
        SELECT 1 FROM public.reports_periodicreport
        WHERE id = NEW.about_report_id AND engagement_id = NEW.engagement_id
          AND report_type = 'engagement_results' AND state IN ('issued', 'corrected')
    ) THEN
        RAISE EXCEPTION 'correspondence_entry: a completion letter is about an issued results report of its engagement';
    END IF;
    IF NEW.kind = 'end' AND NEW.refers_to_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.correspondence_entry
        WHERE id = NEW.refers_to_id AND kind = 'start' AND engagement_id = NEW.engagement_id
    ) THEN
        RAISE EXCEPTION 'correspondence_entry: a completion letter refers to the start letter of its engagement';
    END IF;
    RETURN NEW;
END;""",
)


def protect_end_letters(apps, schema_editor):
    replies._execute(schema_editor, ENTRY_FUNCTION_SQL, RELATION_FUNCTION_SQL)


def restore_previous_functions(apps, schema_editor):
    replies._execute(schema_editor, commissions.ENTRY_FUNCTION_SQL, commissions.RELATION_FUNCTION_SQL)


def except_ended(apps, schema_editor):
    """المكتملة والملغاة قبل الميزة. والجارية تدخل القائمة إن صدر تقريرها، وزرها ينشئ كتابها."""
    GapDismissal = apps.get_model("correspondence", "GapDismissal")
    ended = apps.get_model("engagements", "Engagement").objects.filter(status__in=["completed", "cancelled"])
    GapDismissal.objects.bulk_create(
        GapDismissal(engagement_id=pk, kind="end", reason=REASON) for pk in ended.values_list("pk", flat=True)
    )


def remove_exceptions(apps, schema_editor):
    """ما كتبه `except_ended` وحده: الأسباب التي كتبها المستخدمون منعت التراجع قبل هذه الخطوة."""
    gaps.drop_trigger(apps, schema_editor)
    apps.get_model("correspondence", "GapDismissal").objects.filter(kind="end", by=None).delete()
    gaps.create_trigger(apps, schema_editor)


def refuse_if_used(apps, schema_editor):
    if (
        apps.get_model("correspondence", "Entry").objects.filter(kind="end").exists()
        or apps.get_model("correspondence", "GapDismissal").objects.filter(kind="end").exclude(by=None).exists()
    ):
        raise RuntimeError(
            "لا يُتراجع عن correspondence/0010: في السجل كتب انتهاء أو بنود نواقص أغلقها المستخدمون، والتراجع يمحو مصادرها وأسبابها. "
            "استعد القاعدة وملفاتها معاً من نسخة احتياطية."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("correspondence", "0009_commissions"),
        ("engagements", "0003_workprogramprocedure_authors"),
    ]

    operations = [
        migrations.RemoveConstraint(model_name="entry", name="chk_correspondence_composed_body"),
        migrations.RemoveConstraint(model_name="entry", name="chk_correspondence_commission_source"),
        migrations.RemoveConstraint(model_name="entry", name="chk_correspondence_deferred_reference"),
        migrations.RemoveConstraint(model_name="gapdismissal", name="chk_correspondence_gap_dismissal_actor"),
        migrations.AddField(
            model_name="entry",
            name="about_report",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="reports.periodicreport"
            ),
        ),
        migrations.AddField(
            model_name="entry",
            name="manual_reference",
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AddField(
            model_name="entry",
            name="manual_reference_on",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="entry",
            name="kind",
            field=models.CharField(
                choices=[
                    ("ready", "صادر جاهز"),
                    ("start", "كتاب بدء مهمة"),
                    ("end", "كتاب انتهاء مهمة"),
                    ("general", "كتاب عام"),
                    ("report", "تقرير"),
                    ("incoming", "وارد"),
                ],
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="gapdismissal",
            name="kind",
            field=models.CharField(
                choices=[("start", "كتاب بدء المهمة"), ("end", "كتاب انتهاء المهمة"), ("cancellation", "كتاب إلغاء المهمة")],
                max_length=16,
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("kind__in", ["start", "end", "general"]), _negated=True),
                    ("number__isnull", True),
                    models.Q(("body", ""), _negated=True),
                    _connector="OR",
                ),
                name="chk_correspondence_composed_body",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("commission_source__isnull", True),
                    models.Q(("kind__in", ["start", "end", "general"]), ("number__isnull", False)),
                    _connector="OR",
                ),
                name="chk_correspondence_commission_source",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("defers_commission_ref", False),
                    models.Q(("engagement__isnull", False), ("kind__in", ["start", "end", "general"]), ("number__isnull", True)),
                    _connector="OR",
                ),
                name="chk_correspondence_deferred_reference",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("about_report__isnull", False),
                        ("engagement__isnull", False),
                        ("issuer", 1),
                        ("issuer__isnull", False),
                        ("kind", "end"),
                    ),
                    models.Q(
                        models.Q(("kind", "end"), _negated=True),
                        ("about_report__isnull", True),
                        ("manual_reference", ""),
                        ("manual_reference_on__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="chk_correspondence_end_letter",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("manual_reference", ""), ("manual_reference_on__isnull", True)),
                    models.Q(
                        models.Q(("manual_reference", ""), _negated=True),
                        ("manual_reference_on__isnull", False),
                        ("refers_to__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="chk_correspondence_manual_reference",
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.UniqueConstraint(
                condition=models.Q(("is_deleted", False), ("kind", "end"), models.Q(("status", "cancelled"), _negated=True)),
                fields=("engagement",),
                name="uniq_correspondence_active_end",
            ),
        ),
        migrations.AddConstraint(
            model_name="gapdismissal",
            constraint=models.CheckConstraint(
                condition=models.Q(("by__isnull", False), ("kind__in", ["start", "end"]), _connector="OR"),
                name="chk_correspondence_gap_dismissal_actor",
            ),
        ),
        migrations.RunPython(protect_end_letters, restore_previous_functions),
        migrations.RunPython(except_ended, remove_exceptions),
        migrations.RunPython(migrations.RunPython.noop, refuse_if_used),
    ]
