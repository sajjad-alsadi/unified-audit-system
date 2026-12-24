"""قالب طباعة تقرير نتائج التدقيق يثبت باعتماده (docs/specs/correspondence.md §12.3).

ما اعتُمد قبل هذه الهجرة يبقى بالقالب القديم إصداراً وتصحيحاً، فيُكتب له «legacy» وحده دون مساس بلقطته أو بصمته أو ملفه.
وعلى PostgreSQL يُضاف إلى دالة reports/0009، بلا نقص فيها، أن القالب يُكتب مرة واحدة عند الاعتماد. تُستبدل بعد الكتابة لا قبلها.
"""
from importlib import import_module

from django.db import migrations, models

FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reports_official_reference_write_once() RETURNS trigger AS $$
DECLARE
    approving boolean := OLD.state = 'under_review' AND NEW.state = 'approved';
    issuing boolean := OLD.state = 'approved' AND NEW.state = 'issued';
BEGIN
    IF (NEW.official_reference IS DISTINCT FROM OLD.official_reference AND (OLD.official_reference <> '' OR NOT issuing))
       OR (NEW.official_dated_on IS DISTINCT FROM OLD.official_dated_on AND (OLD.official_dated_on IS NOT NULL OR NOT issuing))
       OR (NEW.approved_issuer IS DISTINCT FROM OLD.approved_issuer
           AND (OLD.approved_issuer IS NOT NULL OR NOT (issuing OR approving)))
       OR (NEW.approved_at IS DISTINCT FROM OLD.approved_at AND (OLD.approved_at IS NOT NULL OR NOT approving)) THEN
        RAISE EXCEPTION 'reports_periodicreport official number and approval are write-once';
    END IF;
    IF NEW.state <> OLD.state
       AND OLD.state IN ('approved', 'issued', 'corrected')
       AND (OLD.state, NEW.state) NOT IN (('approved', 'issued'), ('issued', 'corrected')) THEN
        RAISE EXCEPTION 'reports_periodicreport state after approval is write-once: % to % blocked', OLD.state, NEW.state;
    END IF;
    IF NEW.template_family IS DISTINCT FROM OLD.template_family
       AND NOT (approving AND OLD.template_family = '' AND NEW.template_family = 'v2') THEN
        RAISE EXCEPTION 'reports_periodicreport template family is write-once at approval';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
""".replace("%", "%%")


def keep_the_old_template(apps, schema_editor):
    apps.get_model("reports", "PeriodicReport").objects.filter(
        report_type="engagement_results", state__in=("approved", "issued", "corrected")
    ).update(template_family="legacy")


def protect_family(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(FUNCTION_SQL)


def restore_previous_function(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(import_module("apps.reports.migrations.0009_official_reference_trigger").FUNCTION_SQL)


class Migration(migrations.Migration):

    dependencies = [("reports", "0013_report_preparers_protection")]

    operations = [
        migrations.AddField(
            model_name="periodicreport",
            name="template_family",
            field=models.CharField(blank=True, editable=False, max_length=16),
        ),
        migrations.AddConstraint(
            model_name="periodicreport",
            constraint=models.CheckConstraint(
                condition=models.Q(("template_family__in", ("", "legacy", "v2"))),
                name="report_template_family_is_known",
            ),
        ),
        migrations.RunPython(keep_the_old_template, migrations.RunPython.noop),
        migrations.RunPython(protect_family, restore_previous_function),
    ]
