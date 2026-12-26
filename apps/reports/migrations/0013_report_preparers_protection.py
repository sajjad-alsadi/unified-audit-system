"""مُعدّو التقرير لا يُحذفون ولا يُستبدلون في القاعدة نفسها، وترتيب طباعتهم وحده يتغير (PRD 9.3؛ docs/specs/reporting.md §2.6).

على الصف يقوم منع صاحبه من مراجعة التقرير واعتماده ولو خرج من الفريق، وحماية النموذج يتجاوزها SQL مباشر.
وعلى غير PostgreSQL لا يفعل الترحيل شيئاً، مثل reports/0007.
"""
from django.db import migrations

from apps.core.app_role import revoke_from_app_role

FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reports_preparers_kept() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'reports_reportpreparer rows are kept: DELETE blocked';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.report_id IS DISTINCT FROM OLD.report_id
       OR NEW.user_id IS DISTINCT FROM OLD.user_id THEN
        RAISE EXCEPTION 'reports_reportpreparer: only the position may change';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
"""

REVOKED = {"reports_reportpreparer": ("DELETE", "TRUNCATE", "TRIGGER")}


def create_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(FUNCTION_SQL)
    schema_editor.execute("DROP TRIGGER IF EXISTS reports_preparers_kept_trg ON reports_reportpreparer;")
    schema_editor.execute(
        "CREATE TRIGGER reports_preparers_kept_trg BEFORE UPDATE OR DELETE ON reports_reportpreparer"
        " FOR EACH ROW EXECUTE FUNCTION reports_preparers_kept();"
    )


def drop_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("DROP TRIGGER IF EXISTS reports_preparers_kept_trg ON reports_reportpreparer;")
    schema_editor.execute("DROP FUNCTION IF EXISTS reports_preparers_kept();")


def restrict_app_role(apps, schema_editor):
    revoke_from_app_role(schema_editor.connection, REVOKED)


class Migration(migrations.Migration):

    dependencies = [("reports", "0012_report_period_and_meeting")]

    operations = [
        migrations.RunPython(create_trigger, drop_trigger),
        # لا تُعاد الصلاحيات عند التراجع، كما في reports/0009: لا كود سابق يحتاجها
        migrations.RunPython(restrict_app_role, migrations.RunPython.noop),
    ]
