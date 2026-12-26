"""الرقم الرسمي للتقرير وتاريخه ورمز مُصدِره ووقت اعتماده تُكتب مرة واحدة في القاعدة نفسها (س4.4، D5؛ docs/specs/correspondence.md §12.1).

كل منها يُكتب في خطوته وحدها كما في `PeriodicReport._check_official_number`: الرقم وتاريخه عند الإصدار، ووقت الاعتماد عنده،
ورمز المُصدِر عنده أو عند إصدار ما اعتُمد قبل حفظه. ولذلك لا ترجع الحالة بعد الاعتماد: لو رجعت لأعاد اعتماد جديد
كتابة وقت لم يُحفظ في الأول. وعلى غير PostgreSQL لا يفعل الترحيل شيئاً، مثل reports/0007.
"""
from django.db import migrations

from apps.core.app_role import revoke_from_app_role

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
    RETURN NEW;
END;
$$ LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp;
""".replace("%", "%%")

REVOKED = {"reports_periodicreport": ("TRUNCATE", "TRIGGER")}


def create_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(FUNCTION_SQL)
    schema_editor.execute("DROP TRIGGER IF EXISTS reports_official_reference_write_once_trg ON reports_periodicreport;")
    schema_editor.execute(
        "CREATE TRIGGER reports_official_reference_write_once_trg BEFORE UPDATE ON reports_periodicreport"
        " FOR EACH ROW EXECUTE FUNCTION reports_official_reference_write_once();"
    )


def drop_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("DROP TRIGGER IF EXISTS reports_official_reference_write_once_trg ON reports_periodicreport;")
    schema_editor.execute("DROP FUNCTION IF EXISTS reports_official_reference_write_once();")


def restrict_app_role(apps, schema_editor):
    revoke_from_app_role(schema_editor.connection, REVOKED)


class Migration(migrations.Migration):

    dependencies = [("reports", "0008_official_reference")]

    operations = [
        migrations.RunPython(create_trigger, drop_trigger),
        # لا تُعاد الصلاحيات عند التراجع، كما في auditlog/0007: لا كود سابق يحتاجها
        migrations.RunPython(restrict_app_role, migrations.RunPython.noop),
    ]
